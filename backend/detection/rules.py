# -*- coding: utf-8 -*-
"""Threat rules. Each is a plain function from observed numbers to findings.

They report suspicious patterns, not attacks: the same numbers can come from
backups, updates, games or a scanner you run yourself. Every message therefore
says "possible" or only states what was measured.

Limits come from ``settings`` and are read on each call.
"""
from collections import Counter, defaultdict
from dataclasses import replace
from statistics import median
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from backend.core.config import settings
from backend.detection.findings import Finding, severity_rank
from backend.detection.tcp_activity import Attempt, TcpSnapshot, top_values

PORT_SCAN_OUTBOUND = "PORT_SCAN_OUTBOUND"
PORT_SCAN_INBOUND = "PORT_SCAN_INBOUND"
HOST_SWEEP = "HOST_SWEEP"
CONNECTION_BURST = "CONNECTION_BURST"
FAILED_CONNECTIONS = "FAILED_CONNECTIONS"
UPLOAD_SURGE = "UPLOAD_SURGE"
DOWNLOAD_SURGE = "DOWNLOAD_SURGE"
ICMP_SURGE = "ICMP_SURGE"
DNS_SURGE = "DNS_SURGE"
SYN_FLOOD = "SYN_FLOOD"

# How far past the limit counts as "far exceeds" and raises the severity at once.
_FAR_EXCEEDS = 3.0


def _severity(observed: float, limit: float) -> str:
    return "WARNING" if observed >= limit * _FAR_EXCEEDS else "MEDIUM"


def _ignored(host: str) -> bool:
    return host in settings.THREAT_IGNORE_HOSTS


# Source addresses can be faked, so one attacker could otherwise open an alert per
# made-up address. Above this many at once, a rule reports a single finding.
MAX_LISTED = 5
SEVERAL = "several sources"

_UNKNOWN_PROGRAM = "Not identified"


# What a merged finding says, and what it counted.
_MERGED = {
    PORT_SCAN_OUTBOUND: ("Possible port scan: this PC tried many ports on several hosts ({n} at once)", "Hosts scanned"),
    PORT_SCAN_INBOUND: (
        "Possible port scan: several addresses ({n} at once) tried many ports on this PC. Addresses can be faked",
        "Addresses",
    ),
    HOST_SWEEP: ("Possible network sweep: this PC tried several ports ({n} at once) on many hosts", "Ports swept"),
}


def merge(findings: List[Finding]) -> Finding:
    """One finding for several of the same type, as serious as the worst of them."""
    ranked = sorted(findings, key=lambda f: (-severity_rank(f.severity), -(f.observed_value or 0.0)))
    worst = ranked[0]
    message, noun = _MERGED[worst.alert_type]
    programs = sorted({
        value for f in findings for label, value in f.evidence
        if label == "Programs" and value != _UNKNOWN_PROGRAM
    })
    return replace(
        worst,
        source=SEVERAL,
        message=message.format(n=len(findings)),
        evidence=(
            (noun, str(len(findings))),
            ("Most active", ", ".join(f"{f.source} ({f.observed_value:.0f})" for f in ranked[:3])),
        )
        + ((("Programs", top_values(programs, 5)),) if programs else ())
        + tuple(e for e in worst.evidence if e[0] == "Limit"),
    )


def _collapse(findings: List[Finding]) -> List[Finding]:
    return findings if len(findings) <= MAX_LISTED else [merge(findings)]


# ─── Connection patterns ─────────────────────────────────────────────────────

def scanned_hosts(attempts: Iterable[Attempt]) -> Dict[str, Set[int]]:
    """Hosts on which this PC tried many ports, with those ports."""
    ports_by_host: Dict[str, Set[int]] = defaultdict(set)
    for _, host, port in attempts:
        ports_by_host[host].add(port)
    return {
        host: ports for host, ports in sorted(ports_by_host.items())
        if len(ports) >= settings.THREAT_SCAN_PORTS and not _ignored(host)
    }


def swept_ports(attempts: Iterable[Attempt]) -> Dict[int, Set[str]]:
    """Ports this PC tried on many hosts, with those hosts."""
    hosts_by_port: Dict[int, Set[str]] = defaultdict(set)
    for _, host, port in attempts:
        if port not in settings.THREAT_WEB_PORTS and not _ignored(host):
            hosts_by_port[port].add(host)
    return {
        port: hosts for port, hosts in sorted(hosts_by_port.items())
        if len(hosts) >= settings.THREAT_SWEEP_HOSTS
    }


def outbound_port_scans(attempts: Iterable[Attempt], programs: Dict[str, Set[str]]) -> List[Finding]:
    """This PC trying many different ports on one host."""
    limit = settings.THREAT_SCAN_PORTS
    return _collapse([
        Finding(
            alert_type=PORT_SCAN_OUTBOUND,
            source=host,
            severity=_severity(len(ports), limit),
            message=f"Possible port scan: this PC tried {len(ports)} different ports on {host} within a minute",
            metric_name="distinct_ports",
            observed_value=float(len(ports)),
            threshold_value=float(limit),
            evidence=(
                ("Ports tried", top_values(sorted(ports))),
                ("Programs", top_values(sorted(programs.get(host, ()))) or _UNKNOWN_PROGRAM),
                ("Limit", f"{limit} ports on one host in 60 s"),
            ),
        )
        for host, ports in scanned_hosts(attempts).items()
    ])


def inbound_port_scans(ports_by_source: Dict[str, Set[int]]) -> List[Finding]:
    """One host trying many different ports on this PC."""
    limit = settings.THREAT_SCAN_PORTS
    return _collapse([
        Finding(
            alert_type=PORT_SCAN_INBOUND,
            source=source,
            severity=_severity(len(ports), limit),
            message=f"Possible port scan: {source} tried {len(ports)} different ports on this PC within a minute",
            metric_name="distinct_ports",
            observed_value=float(len(ports)),
            threshold_value=float(limit),
            evidence=(
                ("Ports tried", top_values(sorted(ports))),
                ("Limit", f"{limit} ports from one host in 60 s"),
                ("Seen in", "TCP packet headers"),
            ),
        )
        for source, ports in sorted(ports_by_source.items())
        if len(ports) >= limit and not _ignored(source)
    ])


def host_sweeps(attempts: Iterable[Attempt]) -> List[Finding]:
    """This PC trying the same port on many hosts. Web ports are normal browsing."""
    limit = settings.THREAT_SWEEP_HOSTS
    return _collapse([
        Finding(
            alert_type=HOST_SWEEP,
            source=f"port {port}",
            severity=_severity(len(hosts), limit),
            message=f"Possible network sweep: this PC tried port {port} on {len(hosts)} different hosts within a minute",
            metric_name="distinct_hosts",
            observed_value=float(len(hosts)),
            threshold_value=float(limit),
            evidence=(
                ("Hosts tried", top_values(sorted(hosts), 8)),
                ("Limit", f"{limit} hosts on one port in 60 s"),
            ),
        )
        for port, hosts in swept_ports(attempts).items()
    ])


def connection_burst(attempts: Set[Attempt], baseline: Optional[float]) -> List[Finding]:
    """Far more new outbound connections than this PC usually makes."""
    if baseline is None:
        return []
    limit = max(float(settings.THREAT_NEW_CONNECTIONS), baseline * settings.THREAT_BASELINE_FACTOR)
    if len(attempts) < limit:
        return []
    hosts = Counter(host for _, host, _ in attempts)
    return [Finding(
        alert_type=CONNECTION_BURST,
        source="host",
        severity=_severity(len(attempts), limit),
        message=f"This PC opened {len(attempts)} new connections within a minute, against a usual {baseline:.0f}",
        metric_name="new_connections",
        observed_value=float(len(attempts)),
        threshold_value=round(limit, 1),
        evidence=(
            ("Different hosts", str(len(hosts))),
            ("Most contacted", ", ".join(f"{h} ({n})" for h, n in hosts.most_common(3))),
            ("Usual level", f"{baseline:.0f} a minute"),
            ("Limit", f"{limit:.0f} a minute"),
        ),
    )]


def failed_connections(failures: Set[Attempt]) -> List[Finding]:
    """Many outbound attempts refused or left unanswered."""
    limit = settings.THREAT_FAILED_CONNECTIONS
    if len(failures) < limit:
        return []
    targets = Counter((host, port) for _, host, port in failures)
    return [Finding(
        alert_type=FAILED_CONNECTIONS,
        source="host",
        severity=_severity(len(failures), limit),
        message=f"{len(failures)} connection attempts from this PC were refused or unanswered within a minute",
        metric_name="failed_connections",
        observed_value=float(len(failures)),
        threshold_value=float(limit),
        evidence=(
            ("Most affected", ", ".join(f"{h} port {p} ({n})" for (h, p), n in targets.most_common(3))),
            ("Different targets", str(len(targets))),
            ("Limit", f"{limit} in 60 s"),
        ),
    )]


def syn_flood(tcp: TcpSnapshot) -> List[Finding]:
    """Connection requests arriving much faster than a client would send them."""
    limit = settings.THREAT_SYN_PER_SECOND
    rate = tcp.syn_in_per_second
    if rate < limit:
        return []
    return [Finding(
        alert_type=SYN_FLOOD,
        source="host",
        severity=_severity(rate, limit),
        message=f"Possible SYN flood: {rate:.0f} connection requests a second reached this PC for 10 s",
        metric_name="syn_per_second",
        observed_value=round(rate, 1),
        threshold_value=float(limit),
        evidence=(
            ("Different sources", f"{tcp.syn_in_sources}" + (" or more" if tcp.sources_capped else "")),
            ("Limit", f"{limit:g} a second for 10 s"),
            ("Seen in", "TCP packet headers"),
        ),
    )]


# ─── Rates against a baseline ────────────────────────────────────────────────

def surge(
    alert_type: str,
    samples: Sequence[Tuple[float, float]],
    baseline: Optional[float],
    floor: float,
    seconds: float,
    *,
    label: str,
    unit: str,
    metric_name: str,
    fixed_severity: Optional[str] = None,
) -> List[Finding]:
    """A rate that stays above both a fixed floor and several times its usual level.

    ``samples`` are (timestamp, rate) within the last ``seconds``. At least 80% of
    them must be over the limit, so one spike is not a surge. Without a baseline or
    enough samples there is nothing to compare against, and nothing is reported.
    """
    if baseline is None or len(samples) < 5 or samples[-1][0] - samples[0][0] < seconds * 0.8:
        return []
    limit = max(floor, baseline * settings.THREAT_BASELINE_FACTOR)
    rates = [rate for _, rate in samples]
    if sum(rate >= limit for rate in rates) < 0.8 * len(rates):
        return []
    typical = median(rates)
    return [Finding(
        alert_type=alert_type,
        source="host",
        severity=fixed_severity or _severity(typical, limit),
        message=f"{label} held at about {typical:.0f} {unit} for {seconds:.0f} s, against a usual {baseline:.1f}",
        metric_name=metric_name,
        observed_value=round(typical, 1),
        threshold_value=round(limit, 1),
        evidence=(
            ("Peak", f"{max(rates):.1f} {unit}"),
            ("Usual level", f"{baseline:.1f} {unit}"),
            ("Limit", f"{limit:.0f} {unit}, held for {seconds:.0f} s"),
        ),
        escalates=fixed_severity is None,
    )]
