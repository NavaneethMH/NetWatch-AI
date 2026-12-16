# -*- coding: utf-8 -*-
"""Feeds existing telemetry to the threat rules and remembers what is usual.

Reads only what the collectors already gather: the connection table, interface
throughput, protocol counts and TCP headers. It never probes anything itself.
"""
import logging
import time
from collections import defaultdict, deque
from statistics import median
from typing import Deque, Dict, Iterable, List, Optional, Set, Tuple

from backend.core.config import settings
from backend.detection import rules
from backend.detection.findings import ThreatReport
from backend.detection.tcp_activity import Attempt, TcpActivity, TcpSnapshot

logger = logging.getLogger("netwatch.detection")

EVALUATE_EVERY_SECONDS = 5.0
_WINDOW = 60.0
# Telemetry older than this no longer describes the present.
_FRESH_SECONDS = 30.0

_TABLE_TYPES = (
    rules.PORT_SCAN_OUTBOUND, rules.HOST_SWEEP, rules.CONNECTION_BURST, rules.FAILED_CONNECTIONS,
)
_HEADER_TYPES = (rules.PORT_SCAN_INBOUND, rules.SYN_FLOOD, rules.ICMP_SURGE, rules.DNS_SURGE)
_RATE_TYPES = (rules.UPLOAD_SURGE, rules.DOWNLOAD_SURGE)
THREAT_TYPES = _TABLE_TYPES + _HEADER_TYPES + _RATE_TYPES


class RollingBaseline:
    """The usual level of a rate: the median of its recent one-minute medians.

    Medians ignore short spikes. A level that lasts most of the half hour becomes
    the new normal, so a lasting change stops alerting by itself.
    """

    def __init__(self, minutes: int = 30, needed: int = 5) -> None:
        self._needed = needed
        self._keep_seconds = minutes * 60.0 * 1.5
        self._minutes: Deque[Tuple[int, float]] = deque(maxlen=minutes)
        self._current: Optional[int] = None
        self._values: List[float] = []

    def add(self, now: float, value: float) -> None:
        minute = int(now // 60)
        if minute != self._current:
            if self._values and self._current is not None:
                self._minutes.append((self._current, median(self._values)))
            self._current, self._values = minute, []
        self._values.append(value)

    def value(self, now: float) -> Optional[float]:
        """None until enough minutes are known."""
        recent = [v for m, v in self._minutes if 0 <= now - m * 60 <= self._keep_seconds]
        return median(recent) if len(recent) >= self._needed else None


class ConnectionHistory:
    """Finds new and unanswered outbound connections between table scans."""

    def __init__(self) -> None:
        self._known: Dict[Attempt, float] = {}
        self._waiting: Dict[Attempt, float] = {}
        self._new: Deque[Tuple[float, Attempt, Optional[str]]] = deque(maxlen=20_000)
        self._failed: Deque[Tuple[float, Attempt]] = deque(maxlen=20_000)
        self.last_scan = 0.0

    def update(self, connections: Iterable, scan_ts: float) -> None:
        connections = list(connections)
        if not connections or scan_ts == self.last_scan:
            return  # an empty table means the scan was refused, not that nothing is open
        # After a long pause, or a clock set back, everything looks new. Learn it
        # without counting it.
        first = not 0 < scan_ts - self.last_scan <= _WINDOW
        if first:
            self._known.clear()
            self._waiting.clear()
            self._new.clear()
            self._failed.clear()
        self.last_scan = scan_ts

        listening = {c.local_port for c in connections if c.state == "LISTEN"}
        waiting: Dict[Attempt, float] = {}
        for c in connections:
            if c.protocol != "TCP" or not c.remote_ip or c.remote_port is None or c.local_port is None:
                continue
            if _is_loopback(c.remote_ip):
                continue
            attempt = (c.local_port, c.remote_ip.split("%")[0], c.remote_port)
            if c.local_port in listening:
                # Remembered, because it must not look like our own attempt once the
                # program stops listening and its connections linger.
                self._known[attempt] = scan_ts
                continue
            if attempt not in self._known and not first:
                self._new.append((scan_ts, attempt, c.process_name))
            self._known[attempt] = scan_ts
            if c.state == "SYN_SENT":
                since = self._waiting.get(attempt)
                waiting[attempt] = scan_ts if since is None else since
                # Still waiting a whole scan later: nobody answered.
                # Timed from its start, like the attempt itself, so both leave the
                # window together and a finished scan does not read as failures.
                if since is not None:
                    self._failed.append((since, attempt))
        self._waiting = waiting
        # Closed connections linger in TIME_WAIT for minutes; forget them after that.
        self._known = {a: ts for a, ts in self._known.items() if scan_ts - ts <= 300.0}

    def recent(self, now: float) -> Tuple[Set[Attempt], Set[Attempt], Dict[str, Set[str]]]:
        """New attempts, failed attempts, and program names by remote host."""
        programs: Dict[str, Set[str]] = defaultdict(set)
        new: Set[Attempt] = set()
        for ts, attempt, program in self._new:
            if 0 <= now - ts <= _WINDOW:
                new.add(attempt)
                if program:
                    programs[attempt[1]].add(program)
        failed = {attempt for ts, attempt in self._failed if 0 <= now - ts <= _WINDOW}
        return new, failed, programs


def _is_loopback(address: str) -> bool:
    return address.startswith("127.") or address == "::1" or address.startswith("::ffff:127.")


class ThreatDetector:
    """Call ``observe`` on every telemetry tick; it evaluates every few seconds."""

    def __init__(self, tcp_activity: Optional[TcpActivity] = None) -> None:
        self.tcp_activity = tcp_activity or TcpActivity()
        self._connections = ConnectionHistory()
        self._rates: Dict[str, Deque[Tuple[float, float]]] = defaultdict(lambda: deque(maxlen=600))
        self._baselines: Dict[str, RollingBaseline] = defaultdict(RollingBaseline)
        self._available_since: Dict[str, float] = {}
        self._last_window_id: Optional[str] = None
        self._headers_seen = 0.0
        self._rates_seen = 0.0
        self._last_evaluation = 0.0
        # Conditions last found through packet headers, and when. Without headers,
        # their silence in the coarser connection table proves nothing.
        self._found_in_headers: Dict[Tuple[str, str], float] = {}

    def observe(
        self,
        net_snap=None,
        protocol_window=None,
        connections: Iterable = (),
        connections_scan_ts: float = 0.0,
        now: Optional[float] = None,
    ) -> Optional[ThreatReport]:
        """Take in telemetry. Returns a report when an evaluation was due."""
        now = now if now is not None else time.time()
        if not settings.THREAT_DETECTION_ENABLED:
            # Lets alerts raised before it was switched off clear normally.
            for alert_type in THREAT_TYPES:
                self._available_since.setdefault(alert_type, now)
            return ThreatReport(available_since=dict(self._available_since))

        self._notice_gap(now)
        self._take_rates(net_snap, now)
        self._take_protocols(protocol_window, now)
        self._connections.update(connections, connections_scan_ts)

        if 0 <= now - self._last_evaluation < EVALUATE_EVERY_SECONDS:
            return None
        self._last_evaluation = now
        return self._evaluate(now)

    def _notice_gap(self, now: float) -> None:
        """After sleep or a clock set back, nothing was being watched in between."""
        if self._last_evaluation and not 0 <= now - self._last_evaluation <= _FRESH_SECONDS:
            self._available_since.clear()
            self._rates.clear()
            self._headers_seen = self._rates_seen = self._last_evaluation = 0.0

    # ── telemetry in ─────────────────────────────────────────────────────────
    def _add_rate(self, name: str, value: Optional[float], now: float) -> None:
        if value is None or value < 0:
            return
        self._rates[name].append((now, value))
        self._baselines[name].add(now, value)

    def _take_rates(self, net_snap, now: float) -> None:
        if net_snap is None or net_snap.status != "LIVE":
            return
        rates = (net_snap.download_mbps, net_snap.upload_mbps)
        # Counter glitches after sleep can read as tens of Gbps; those are not traffic.
        if any(r is None or r > settings.THREAT_MAX_PLAUSIBLE_MBPS for r in rates):
            return
        self._rates_seen = now
        self._add_rate("download", rates[0], now)
        self._add_rate("upload", rates[1], now)

    def _take_protocols(self, window, now: float) -> None:
        if window is None or window.status != "LIVE" or window.window_id == self._last_window_id:
            return
        if now - window.timestamp > _FRESH_SECONDS:
            return
        self._last_window_id = window.window_id
        self._headers_seen = now
        seconds = max(0.1, window.window_duration_seconds)
        self._add_rate("icmp", window.icmp_packets / seconds, now)
        self._add_rate("dns", window.dns_packets / seconds, now)

    # ── evaluation ───────────────────────────────────────────────────────────
    def _note_available(self, types: Iterable[str], usable: bool, now: float) -> None:
        for alert_type in types:
            if usable:
                self._available_since.setdefault(alert_type, now)
            else:
                self._available_since.pop(alert_type, None)

    def _recent_rates(self, name: str, seconds: float, now: float) -> List[Tuple[float, float]]:
        return [(ts, rate) for ts, rate in self._rates[name] if 0 <= now - ts <= seconds]

    def _evaluate(self, now: float) -> ThreatReport:
        headers = now - self._headers_seen <= _FRESH_SECONDS
        table = abs(now - self._connections.last_scan) <= _FRESH_SECONDS
        self._note_available(_HEADER_TYPES, headers, now)
        self._note_available(_TABLE_TYPES, headers or table, now)
        self._note_available(_RATE_TYPES, now - self._rates_seen <= _FRESH_SECONDS, now)

        tcp = self.tcp_activity.snapshot(now) if headers else TcpSnapshot()
        new, unanswered, programs = self._connections.recent(now)
        attempts = new | tcp.attempts_out

        found = rules.outbound_port_scans(attempts, programs) + rules.host_sweeps(attempts)
        # The two sources see different numbers of connections, so each has its
        # own usual level.
        counted = tcp.attempts_out if headers else new
        usual = self._baselines["connections:headers" if headers else "connections:table"]
        # A scan is also a burst of connections and failures. Those attempts are
        # already reported, so the next two rules look at the others.
        scanned, swept = rules.scanned_hosts(attempts), rules.swept_ports(attempts)

        def unreported(some: Set[Attempt]) -> Set[Attempt]:
            return {a for a in some if a[1] not in scanned and a[2] not in swept}

        counted = unreported(counted)
        found += rules.connection_burst(counted, usual.value(now))
        # A reset only counts if it answers an attempt of ours; anyone can fake one.
        found += rules.failed_connections(unreported(unanswered | (tcp.refused & attempts)))
        if headers or table:
            usual.add(now, float(len(counted)))
        for finding in found:
            key = (finding.alert_type, finding.source)
            if headers:
                # The alert service may file it under the shared source instead.
                self._found_in_headers[key] = now
                self._found_in_headers[(finding.alert_type, rules.SEVERAL)] = now
            else:
                self._found_in_headers.pop(key, None)
        # Kept well past the day after which the alert service closes unchecked alerts.
        self._found_in_headers = {k: ts for k, ts in self._found_in_headers.items() if 0 <= now - ts <= 2 * 86_400}

        found += rules.inbound_port_scans(tcp.ports_by_source)
        found += rules.syn_flood(tcp)

        for alert_type, name, floor, seconds, label, unit, metric, severity in (
            (rules.UPLOAD_SURGE, "upload", settings.THREAT_UPLOAD_MBPS, 60.0,
             "Upload", "Mbps", "upload_mbps", None),
            (rules.DOWNLOAD_SURGE, "download", settings.THREAT_DOWNLOAD_MBPS, 60.0,
             "Download", "Mbps", "download_mbps", "INFO"),
            (rules.ICMP_SURGE, "icmp", settings.THREAT_ICMP_PER_SECOND, 30.0,
             "ICMP (ping) traffic", "packets/s", "icmp_per_second", None),
            (rules.DNS_SURGE, "dns", settings.THREAT_DNS_PER_SECOND, 30.0,
             "DNS traffic", "packets/s", "dns_per_second", None),
        ):
            found += rules.surge(
                alert_type, self._recent_rates(name, seconds, now), self._baselines[name].value(now),
                floor, seconds, label=label, unit=unit, metric_name=metric, fixed_severity=severity,
            )
        headers_since = self._available_since.get(rules.PORT_SCAN_INBOUND)
        return ThreatReport(
            findings=found,
            available_since=dict(self._available_since),
            source_since={key: headers_since for key in self._found_in_headers},
        )


threat_detector = ThreatDetector()
