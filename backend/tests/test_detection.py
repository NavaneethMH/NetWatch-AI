# -*- coding: utf-8 -*-
"""Detection rules on synthetic telemetry (Phase 3).

Addresses come from documentation ranges. Nothing here uses real telemetry.
"""
import itertools
import json
import socket
import sqlite3
import struct
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.collectors.packets import PacketCollector, parse_raw_ip_packet
from backend.core.config import Settings, settings
from backend.database.alert_repository import alert_repo, dump_evidence, load_evidence
from backend.database.migrations import run_migrations
from backend.database.models import AlertModel
from backend.database.session import SessionLocal
from backend.detection import rules
from backend.detection.catalog import CATEGORIES, describe, types_in
from backend.detection.connectivity import PACKET_LOSS, UNREACHABLE, ConnectivityMonitor
from backend.detection.findings import Finding, ThreatReport
from backend.detection.tcp_activity import TcpActivity, TcpEvent, TcpSnapshot
from backend.detection.threats import THREAT_TYPES, ConnectionHistory, RollingBaseline, ThreatDetector
from backend.main import app
from backend.schemas.latency import LatencySnapshot
from backend.services.alert_service import UNCHECKED_EXPIRES_SECONDS, AlertService

ME = "192.0.2.10"
OTHER = "198.51.100.7"
TARGET = "203.0.113.1"
T0 = 1_800_000_000.0
KEY = "secret-test-key-123"


@pytest.fixture(autouse=True)
def _default_limits(monkeypatch):
    """Judge against the shipped defaults, whatever the local .env says."""
    for name in dir(Settings):
        if name.startswith(("ALERT_", "THREAT_")):
            monkeypatch.setattr(settings, name, getattr(Settings, name))
    monkeypatch.setattr(settings, "API_KEY", KEY)


@pytest.fixture
def db():
    session = SessionLocal()
    session.query(AlertModel).delete()
    session.commit()
    yield session
    session.query(AlertModel).delete()
    session.commit()
    session.close()


def kinds(findings):
    return {f.alert_type for f in findings}


# ─── Packet loss and reachability ────────────────────────────────────────────

_ids = itertools.count()


def probe(received, sent=4, ts=None, status=None, target=TARGET):
    n = next(_ids)
    if status is None:
        status = "LIVE" if received == sent else "PARTIAL" if received else "UNREACHABLE"
    return LatencySnapshot(
        probe_id=f"probe-{n}", target=target, status=status, is_reachable=received > 0,
        packets_sent=sent, packets_received=received,
        packet_loss_percent=None if status == "ERROR" else 100.0 * (sent - received) / sent,
        timestamp=T0 + 5 * n if ts is None else ts,
    )


def outcomes(received_per_probe, monitor=None):
    """Feed probes in order; return each verdict as 'TYPE:SEVERITY' or 'TYPE:cleared'."""
    monitor = monitor or ConnectivityMonitor()
    out = []
    for received in received_per_probe:
        for v in monitor.observe(probe(received)):
            out.append(f"{v.alert_type}:{v.finding.severity if v.finding else 'cleared'}")
    return out


def raised(outcome):
    return {o for o in outcome if not o.endswith("cleared")}


@pytest.mark.parametrize("received", [3, 2, 1, 0])
def test_one_bad_probe_raises_nothing(received):
    assert raised(outcomes([4] * 12 + [received] + [4] * 12)) == set()


def test_two_bad_probes_in_a_minute_raise_nothing():
    assert raised(outcomes([4] * 6 + [1, 4, 4, 1] + [4] * 6)) == set()


def test_sustained_loss_raises_a_warning_then_critical():
    assert outcomes([4] * 9 + [2, 2, 2])[-1] == f"{PACKET_LOSS}:WARNING"
    assert outcomes([4] * 6 + [1] * 6)[-1] == f"{PACKET_LOSS}:CRITICAL"


def test_critical_needs_more_than_a_few_bad_probes():
    """Three very bad probes are over 25% loss but too few to call critical."""
    assert raised(outcomes([4, 1, 1, 1])) == {f"{PACKET_LOSS}:WARNING"}


def test_intermittent_loss_is_still_noticed():
    """Never two bad probes in a row, yet every other probe loses a ping."""
    assert f"{PACKET_LOSS}:WARNING" in raised(outcomes([4, 3] * 8))


def test_constant_light_loss_below_the_limit_is_quiet():
    # One ping in 16 is 6%.
    assert raised(outcomes([3, 4, 4, 4] * 6)) == set()


def test_loss_clears_only_once_the_window_is_clean():
    monitor = ConnectivityMonitor()
    assert raised(outcomes([4] * 9 + [1, 1, 1], monitor))
    after = [outcomes([4], monitor) for _ in range(12)]
    cleared = [i for i, o in enumerate(after) if f"{PACKET_LOSS}:cleared" in o]
    assert cleared == [11]  # with one bad probe left, loss is still 6%


def test_the_same_probe_is_counted_once():
    """The alert loop runs more often than the probe."""
    monitor = ConnectivityMonitor()
    bad = probe(0)
    assert [monitor.observe(bad) for _ in range(5)] == [[]] * 5


def test_two_failed_probes_in_a_row_mean_unreachable():
    assert outcomes([4, 4, 0, 0])[-1] == f"{UNREACHABLE}:CRITICAL"


def test_outage_raises_one_kind_of_alert_and_recovers():
    monitor = ConnectivityMonitor()
    assert raised(outcomes([4] * 12 + [0] * 12, monitor)) == {f"{UNREACHABLE}:CRITICAL"}
    # One reply is not a recovery, and the outage does not come back as packet loss.
    assert outcomes([4], monitor) == []
    after = outcomes([4] * 12, monitor)
    assert after[0] == f"{UNREACHABLE}:cleared"
    assert raised(after) == set()


def test_loss_before_an_outage_is_not_blamed_on_the_recovery():
    monitor = ConnectivityMonitor()
    outcomes([4] * 8 + [1, 1, 0, 0, 0], monitor)
    assert raised(outcomes([4] * 12, monitor)) == set()


def test_flapping_target_keeps_its_outage_open():
    monitor = ConnectivityMonitor()
    outcomes([4, 4, 0, 0], monitor)
    assert f"{UNREACHABLE}:cleared" not in outcomes([4, 0, 4, 0, 0, 4, 0], monitor)


def test_probe_that_cannot_run_is_an_outage_but_not_packet_loss():
    monitor = ConnectivityMonitor()
    verdicts = [v for _ in range(3) for v in monitor.observe(probe(0, status="ERROR"))]
    assert {v.alert_type for v in verdicts} == {UNREACHABLE}
    assert "could not be probed" in verdicts[0].finding.message


def test_warm_up_and_missing_probes_are_ignored():
    monitor = ConnectivityMonitor()
    assert monitor.observe(LatencySnapshot(probe_id="warmup", target=TARGET)) == []
    assert monitor.observe(LatencySnapshot(target=TARGET, status="LIVE")) == []


def test_a_long_gap_starts_the_window_again():
    monitor = ConnectivityMonitor()
    for received in (1, 1):
        monitor.observe(probe(received))
    later = T0 + 5 * next(_ids) + 3600
    assert monitor.observe(probe(1, ts=later)) == []


def test_loss_evidence_explains_the_decision():
    monitor = ConnectivityMonitor()
    finding = [v for r in [4] * 9 + [2, 2, 2] for v in monitor.observe(probe(r))][-1].finding
    evidence = dict(finding.evidence)
    assert evidence["Pings lost"] == "6 of 48"
    assert evidence["Probes with loss"] == "3 of 12"


def test_loss_does_not_clear_on_too_few_probes():
    """Right after an outage or a restart there is not enough to judge by."""
    assert outcomes([4] * 5) == [f"{UNREACHABLE}:cleared"] * 4
    assert f"{PACKET_LOSS}:cleared" in outcomes([4] * 6)


def test_changing_the_target_starts_the_window_again():
    monitor = ConnectivityMonitor()
    for received in (1, 1):
        monitor.observe(probe(received))
    assert monitor.observe(probe(1, target="203.0.113.99")) == []


@pytest.mark.parametrize("interval", [5, 61, 300])
def test_an_outage_alerts_at_any_probe_interval(monkeypatch, interval):
    monkeypatch.setattr(settings, "PING_INTERVAL_SECONDS", interval)
    monitor = ConnectivityMonitor()
    assert monitor.observe(probe(0, ts=T0)) == []
    [verdict] = monitor.observe(probe(0, ts=T0 + interval))
    assert verdict.finding.alert_type == UNREACHABLE


# ─── Threat rules ────────────────────────────────────────────────────────────

def attempts(hosts, ports, first_port=50_000):
    local = itertools.count(first_port)
    return {(next(local), host, port) for host in hosts for port in ports}


def hosts(n):
    return [f"198.51.100.{i}" for i in range(1, n + 1)]


def test_outbound_scan_names_the_host_ports_and_program():
    found = rules.outbound_port_scans(attempts([OTHER], range(20, 40)), {OTHER: {"tool.exe"}})
    assert [f.source for f in found] == [OTHER]
    assert found[0].severity == "MEDIUM"
    assert "possible" in found[0].message.lower()
    evidence = dict(found[0].evidence)
    assert evidence["Ports tried"].startswith("20, 21, 22") and "10 more" in evidence["Ports tried"]
    assert evidence["Programs"] == "tool.exe"


def test_many_connections_to_one_port_are_not_a_scan():
    assert rules.outbound_port_scans(attempts([OTHER] * 200, [443]), {}) == []


def test_scan_far_over_the_limit_starts_high():
    assert rules.inbound_port_scans({OTHER: set(range(1, 100))})[0].severity == "WARNING"


def test_web_browsing_is_not_a_sweep_but_file_sharing_to_many_hosts_is():
    assert rules.host_sweeps(attempts(hosts(80), [80, 443])) == []
    assert [f.source for f in rules.host_sweeps(attempts(hosts(30), [445]))] == ["port 445"]


def test_ignored_hosts_are_left_out(monkeypatch):
    monkeypatch.setattr(settings, "THREAT_IGNORE_HOSTS", frozenset({OTHER}))
    assert rules.inbound_port_scans({OTHER: set(range(50))}) == []
    assert rules.outbound_port_scans(attempts([OTHER], range(50)), {}) == []


def test_burst_is_judged_against_this_pcs_usual_level():
    many = attempts(hosts(120), [443])
    assert rules.connection_burst(many, None) == []          # still learning
    assert rules.connection_burst(many, 60.0) == []          # a busy PC: limit is 300
    assert kinds(rules.connection_burst(many, 4.0)) == {rules.CONNECTION_BURST}


def test_failed_connections_need_many_distinct_attempts():
    assert rules.failed_connections(attempts([OTHER], range(19))) == []
    assert kinds(rules.failed_connections(attempts([OTHER], range(20)))) == {rules.FAILED_CONNECTIONS}


def series(rates, step=2.0):
    return [(T0 + i * step, float(r)) for i, r in enumerate(rates)]


def upload(samples, baseline):
    return rules.surge(rules.UPLOAD_SURGE, samples, baseline, 20.0, 60.0,
                       label="Upload", unit="Mbps", metric_name="upload_mbps")


def test_surge_needs_a_sustained_rate_above_floor_and_baseline():
    assert kinds(upload(series([40] * 30), 1.0)) == {rules.UPLOAD_SURGE}
    assert upload(series([40] * 30), 10.0) == []            # 5x the usual 10 is 50
    assert upload(series([15] * 30), 0.1) == []             # 150x normal but tiny
    assert upload(series([1] * 25 + [900] * 5), 1.0) == []  # a short spike
    assert upload(series([40] * 30), None) == []            # nothing to compare with
    assert upload(series([40] * 10), 1.0) == []             # only 18 s of data


def test_no_threat_rule_is_ever_critical():
    tcp = TcpSnapshot(syn_in_per_second=1e6, syn_in_sources=9)
    found = (
        rules.inbound_port_scans({OTHER: set(range(9999))})
        + rules.host_sweeps(attempts(hosts(250), [22]))
        + rules.connection_burst(attempts(hosts(250), range(9)), 0.0)
        + rules.failed_connections(attempts(hosts(250), range(9)))
        + rules.syn_flood(tcp)
        + upload(series([9000] * 30), 1.0)
    )
    assert len(found) == 6
    assert {f.severity for f in found} == {"WARNING"}


def test_baseline_learns_first_and_ignores_spikes():
    base = RollingBaseline()
    for minute in range(5):
        for s in range(30):
            base.add(T0 + minute * 60 + s * 2, 500.0 if s == 0 else 2.0)
        assert base.value(T0 + minute * 60 + 59) is None
    base.add(T0 + 300, 2.0)
    assert base.value(T0 + 300) == 2.0
    assert base.value(T0 + 86_400) is None  # yesterday says nothing about now


@pytest.mark.parametrize("rule, limit", [
    (lambda n: rules.outbound_port_scans(attempts([OTHER], range(n)), {}), 15),
    (lambda n: rules.inbound_port_scans({OTHER: set(range(n))}), 15),
    (lambda n: rules.host_sweeps(attempts(hosts(n), [22])), 25),
    (lambda n: rules.connection_burst(attempts(hosts(n), [443]), 1.0), 100),
    (lambda n: rules.failed_connections(attempts([OTHER], range(n))), 20),
    (lambda n: rules.syn_flood(TcpSnapshot(syn_in_per_second=n)), 200),
])
def test_each_limit_is_exact_and_three_times_it_is_high(rule, limit):
    assert rule(limit - 1) == []
    [at_limit] = rule(limit)
    assert at_limit.severity == "MEDIUM"
    assert at_limit.threshold_value == limit
    if limit * 3 <= 250:
        assert rule(limit * 3 - 1)[0].severity == "MEDIUM"
        assert rule(limit * 3)[0].severity == "WARNING"


def test_surge_allows_a_fifth_of_samples_below_the_limit():
    assert upload(series([40] * 24 + [0] * 6), 1.0)
    assert upload(series([40] * 23 + [0] * 7), 1.0) == []


def test_many_scanning_addresses_become_one_finding():
    """Addresses can be faked, so they must not create an alert each."""
    few = rules.inbound_port_scans({f"198.51.100.{n}": set(range(20)) for n in range(5)})
    assert len(few) == 5
    [one] = rules.inbound_port_scans({f"10.0.{n >> 8}.{n & 255}": set(range(20)) for n in range(2_000)})
    assert one.source == rules.SEVERAL
    assert dict(one.evidence)["Addresses"] == "2000"
    programs = {h: {"tool.exe"} for h in hosts(50)}
    [out] = rules.outbound_port_scans(attempts(hosts(50), range(20)), programs)
    assert dict(out.evidence)["Programs"] == "tool.exe"


# ─── TCP headers ─────────────────────────────────────────────────────────────

SYN, SYN_ACK, ACK, RST_ACK = 0x02, 0x12, 0x10, 0x14


def ipv4(flags, src=OTHER, dst=ME, sport=40_000, dport=22, seq=1, fragment=0):
    tcp = struct.pack("!HHIIBBHHH", sport, dport, seq, 0, 5 << 4, flags, 0, 0, 0)
    head = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(tcp), 0, fragment, 64, 6, 0,
                       socket.inet_aton(src), socket.inet_aton(dst))
    return head + tcp


def test_parser_reports_only_attempts_and_refusals():
    assert parse_raw_ip_packet(ipv4(SYN)).tcp_event == TcpEvent("SYN", OTHER, ME, 40_000, 22)
    assert parse_raw_ip_packet(ipv4(RST_ACK, seq=0)).tcp_event.kind == "REFUSED"
    for packet in (ipv4(SYN_ACK), ipv4(ACK), ipv4(RST_ACK, seq=77), ipv4(SYN, fragment=5), ipv4(SYN)[:30]):
        meta = parse_raw_ip_packet(packet)
        assert meta.tcp_event is None
        assert meta.transport == "TCP"


def test_parser_reads_ipv6_attempts():
    src, dst = "2001:db8::1", "2001:db8::2"
    tcp = struct.pack("!HHIIBBHHH", 1234, 443, 9, 0, 5 << 4, SYN, 0, 0, 0)
    raw = struct.pack("!IHBB16s16s", 6 << 28, len(tcp), 6, 64,
                      socket.inet_pton(socket.AF_INET6, src), socket.inet_pton(socket.AF_INET6, dst)) + tcp
    assert parse_raw_ip_packet(raw).tcp_event == TcpEvent("SYN", src, dst, 1234, 443)


def test_collector_hands_attempts_over_and_still_counts_packets():
    collector, seen = PacketCollector(), []
    collector.register_tcp_callback(seen.append)
    for packet in (ipv4(SYN), ipv4(ACK), ipv4(ACK)):
        collector.record_packet(parse_raw_ip_packet(packet))
    assert len(seen) == 1
    assert collector.finalize_current_window().tcp_packets == 3


def activity():
    return TcpActivity(local_addresses=lambda: {ME})


def test_activity_separates_directions_and_skips_other_machines():
    tcp = activity()
    tcp.record(TcpEvent("SYN", OTHER, ME, 1, 22), T0)
    tcp.record(TcpEvent("SYN", ME, OTHER, 50_000, 443), T0)
    tcp.record(TcpEvent("SYN", "203.0.113.5", "203.0.113.6", 1, 2), T0)  # not ours
    tcp.record(TcpEvent("SYN", ME, ME, 1, 2), T0)                        # to ourselves
    tcp.record(TcpEvent("REFUSED", OTHER, ME, 443, 50_000), T0)          # refused us
    tcp.record(TcpEvent("REFUSED", ME, OTHER, 22, 1), T0)                # we refused them
    snap = tcp.snapshot(T0 + 1)
    assert snap.ports_by_source == {OTHER: {22}}
    assert snap.attempts_out == {(50_000, OTHER, 443)}
    assert snap.refused == {(50_000, OTHER, 443)}


def test_retries_of_one_attempt_count_once():
    tcp = activity()
    for _ in range(5):
        tcp.record(TcpEvent("SYN", ME, OTHER, 50_000, 443), T0)
        tcp.record(TcpEvent("REFUSED", OTHER, ME, 443, 50_000), T0)
    snap = tcp.snapshot(T0)
    assert len(snap.attempts_out) == len(snap.refused) == 1


def test_activity_forgets_after_a_minute_and_stays_bounded():
    tcp = activity()
    for n in range(5_000):
        tcp.record(TcpEvent("SYN", f"10.{n >> 8}.{n & 255}.1", ME, 1, 80), T0)
    for port in range(2_000):
        tcp.record(TcpEvent("SYN", "10.0.0.1", ME, 1, port), T0)
    snap = tcp.snapshot(T0)
    assert len(snap.ports_by_source) == 2_000
    assert len(snap.ports_by_source["10.0.0.1"]) == 256
    assert tcp.snapshot(T0 + 10).syn_in_per_second == 700.0  # counted in full
    assert tcp.snapshot(T0 + 75).ports_by_source == {}
    for minute in range(10):
        tcp.record(TcpEvent("SYN", OTHER, ME, 1, 80), T0 + 60 * minute)
    assert len(tcp._buckets) <= 7


# ─── Connection table ────────────────────────────────────────────────────────

def conn(lport, rip=OTHER, rport=443, state="ESTABLISHED", program="app.exe", proto="TCP"):
    return SimpleNamespace(protocol=proto, local_port=lport, remote_ip=rip, remote_port=rport,
                           state=state, process_name=program)


LISTENER = conn(22, rip=None, rport=None, state="LISTEN")


def test_only_new_outbound_connections_are_counted():
    history = ConnectionHistory()
    history.update([LISTENER, conn(50_000)], T0)                       # already open at start
    history.update([LISTENER, conn(50_000), conn(50_001, rport=8080),
                    conn(22, rip="198.51.100.9", rport=999),           # inbound to our listener
                    conn(50_002, rip="127.0.0.1")], T0 + 5)            # to ourselves
    new, failed, programs = history.recent(T0 + 5)
    assert new == {(50_001, OTHER, 8080)}
    assert failed == set()
    assert programs[OTHER] == {"app.exe"}


def test_closed_connection_lingering_without_a_program_is_not_new():
    history = ConnectionHistory()
    history.update([LISTENER], T0)
    history.update([LISTENER, conn(50_000)], T0 + 5)
    history.update([LISTENER, conn(50_000, state="TIME_WAIT", program=None)], T0 + 10)
    assert len(history._new) == 1


def test_attempt_still_waiting_at_the_next_scan_has_failed():
    history = ConnectionHistory()
    history.update([LISTENER], T0)
    history.update([LISTENER, conn(50_000, state="SYN_SENT")], T0 + 5)
    assert history.recent(T0 + 5)[1] == set()
    history.update([LISTENER, conn(50_000, state="SYN_SENT")], T0 + 10)
    assert history.recent(T0 + 10)[1] == {(50_000, OTHER, 443)}


def test_refused_scan_and_resume_after_sleep_create_no_connections():
    history = ConnectionHistory()
    history.update([LISTENER, conn(50_000)], T0)
    history.update([], T0 + 5)  # access denied
    assert history.last_scan == T0
    history.update([LISTENER] + [conn(51_000 + n, rport=n) for n in range(200)], T0 + 3600)
    assert history.recent(T0 + 3600)[0] == set()


def test_inbound_connections_outliving_their_program_are_not_ours():
    """Closing a server leaves its client connections behind for a while."""
    history = ConnectionHistory()
    clients = [conn(8080, rport=40_000 + n) for n in range(20)]
    history.update([LISTENER], T0)
    history.update([LISTENER, conn(8080, rip=None, rport=None, state="LISTEN")] + clients, T0 + 5)
    history.update([LISTENER] + clients, T0 + 10)  # the program has stopped
    assert history.recent(T0 + 10)[0] == set()


def test_clock_set_back_restarts_the_history():
    history = ConnectionHistory()
    history.update([LISTENER], T0)
    history.update([LISTENER] + [conn(50_000 + n, rport=n) for n in range(30)], T0 + 5)
    back = T0 - 3600
    history.update([LISTENER], back)
    assert history.recent(back)[0] == set()
    history.update([LISTENER, conn(52_000)], back + 5)
    assert history.recent(back + 5)[0] == {(52_000, OTHER, 443)}


# ─── Detector ────────────────────────────────────────────────────────────────

class Host:
    """Drives a detector through synthetic time, one 5 s step at a time."""

    def __init__(self, headers=True):
        self.tcp = activity()
        self.detector = ThreatDetector(self.tcp)
        self.now = T0
        self.headers = headers
        self.open = [LISTENER, conn(49_999)]
        self.windows = itertools.count()

    def step(self, upload=1.0, download=2.0, icmp=2, dns=4, net="LIVE", connections=None):
        self.now += 5
        window = SimpleNamespace(
            status="LIVE" if self.headers else "PERMISSION_REQUIRED", window_id=next(self.windows),
            timestamp=self.now, window_duration_seconds=2.0, icmp_packets=icmp * 2, dns_packets=dns * 2,
        )
        return self.detector.observe(
            net_snap=SimpleNamespace(status=net, download_mbps=download, upload_mbps=upload),
            protocol_window=window,
            connections=self.open if connections is None else connections,
            connections_scan_ts=self.now,
            now=self.now,
        )

    def run(self, seconds, **kwargs):
        return [self.step(**kwargs) for _ in range(int(seconds / 5))]


def seen_in(reports):
    return set().union(*(kinds(r.findings) for r in reports))


def test_an_ordinary_hour_is_silent():
    """Browsing, a few short bursts, some refused connections and quick downloads."""
    host = Host()
    reports = []
    for step in range(720):
        for n in range(step % 4):
            host.tcp.record(TcpEvent("SYN", ME, f"198.51.100.{(step + n) % 250}", 50_000 + step * 4 + n, 443), host.now)
        if step % 60 == 0:
            host.tcp.record(TcpEvent("REFUSED", OTHER, ME, 443, 50_000 + step * 4), host.now)
        burst = 300.0 if step % 100 < 4 else 2.0
        reports.append(host.step(download=burst, upload=burst / 10, dns=90 if step % 50 == 0 else 4))
    assert seen_in(reports) == set()


def test_each_rate_surge_is_found_after_learning():
    for name, kwargs in {
        rules.UPLOAD_SURGE: {"upload": 60.0}, rules.DOWNLOAD_SURGE: {"download": 400.0},
        rules.ICMP_SURGE: {"icmp": 120}, rules.DNS_SURGE: {"dns": 400},
    }.items():
        host = Host()
        assert seen_in(host.run(600)) == set()
        assert seen_in(host.run(90, **kwargs)) == {name}


def test_download_surge_is_low_and_never_escalates():
    host = Host()
    host.run(600)
    finding = host.run(90, download=5_000.0)[-1].findings[0]
    assert (finding.severity, finding.escalates) == ("INFO", False)


def test_a_lasting_change_becomes_the_new_normal():
    host = Host()
    host.run(900)
    reports = host.run(3600, upload=60.0)
    assert rules.UPLOAD_SURGE in seen_in(reports[:30])
    assert seen_in(reports[-30:]) == set()


def test_surges_wait_until_normal_is_known():
    assert seen_in(Host().run(240, upload=500.0, icmp=900)) == set()


def test_impossible_rates_are_not_traffic():
    host = Host()
    host.run(600)
    assert seen_in(host.run(90, upload=18_000.0, download=35_000.0)) == set()


def test_scan_is_one_alert_not_three():
    host = Host()
    host.run(600)
    for port in range(1, 150):
        host.tcp.record(TcpEvent("SYN", ME, OTHER, 50_000 + port, port), host.now)
        host.tcp.record(TcpEvent("REFUSED", OTHER, ME, port, 50_000 + port), host.now)
    assert seen_in([host.step()]) == {rules.PORT_SCAN_OUTBOUND}


def test_outbound_scan_is_found_without_packet_capture():
    host = Host(headers=False)
    host.run(30)
    scan = host.open + [conn(50_000 + p, rport=p, state="SYN_SENT") for p in range(1, 30)]
    reports = host.run(10, connections=scan)
    assert rules.PORT_SCAN_OUTBOUND in seen_in(reports)
    assert "app.exe" in dict(reports[0].findings[0].evidence)["Programs"]
    assert rules.PORT_SCAN_INBOUND not in reports[-1].available_since


def test_inbound_scan_and_flood_are_found_from_headers():
    host = Host()
    host.run(10)
    for port in range(1, 40):
        host.tcp.record(TcpEvent("SYN", OTHER, ME, 40_000, port), host.now)
    assert seen_in(host.run(5)) == {rules.PORT_SCAN_INBOUND}

    host = Host()
    host.run(10)
    for n in range(4_000):
        host.tcp.record(TcpEvent("SYN", f"203.0.113.{n % 200}", ME, n, 443), host.now)
    assert seen_in(host.run(15)) == {rules.SYN_FLOOD}


def test_missing_telemetry_is_reported_as_unavailable():
    host = Host(headers=False)
    report = host.step(net="WARMING_UP", connections=[])
    assert report.findings == [] and report.available_since == {}
    nothing = ThreatDetector(activity()).observe(now=T0)
    assert nothing.findings == [] and nothing.available_since == {}


def test_detection_can_be_switched_off(monkeypatch):
    monkeypatch.setattr(settings, "THREAT_DETECTION_ENABLED", False)
    host = Host()
    for port in range(1, 100):
        host.tcp.record(TcpEvent("SYN", OTHER, ME, 1, port), host.now)
    assert host.step().findings == []


def test_evaluation_is_throttled():
    detector = ThreatDetector(activity())
    assert detector.observe(now=T0) is not None
    assert detector.observe(now=T0 + 2) is None
    assert detector.observe(now=T0 + 5) is not None


def scan_out(host, ports, rip=OTHER):
    for port in ports:
        host.tcp.record(TcpEvent("SYN", ME, rip, 50_000 + port, port), host.now)


def refuse(host, count, rip="203.0.113.50", port=9_000, first=20_000):
    for n in range(count):
        host.tcp.record(TcpEvent("SYN", ME, rip, first + n, port), host.now)
        host.tcp.record(TcpEvent("REFUSED", rip, ME, port, first + n), host.now)


def test_burst_is_found_after_learning():
    host = Host()
    host.run(600)
    for n in range(120):
        host.tcp.record(TcpEvent("SYN", ME, f"198.51.100.{n}", 50_000 + n, 443), host.now)
    assert seen_in([host.step()]) == {rules.CONNECTION_BURST}


def test_unanswered_attempts_count_as_failures_without_capture():
    host = Host(headers=False)
    host.run(30)
    waiting = host.open + [conn(50_000 + n, state="SYN_SENT") for n in range(25)]
    assert rules.FAILED_CONNECTIONS in seen_in(host.run(10, connections=waiting))


def test_faked_resets_are_not_failures():
    host = Host()
    host.run(10)
    for n in range(60):
        host.tcp.record(TcpEvent("REFUSED", OTHER, ME, 443, 30_000 + n), host.now)
    assert seen_in([host.step()]) == set()


def test_a_scan_does_not_hide_unrelated_failures():
    host = Host()
    host.run(10)
    scan_out(host, range(1, 40))
    refuse(host, 30)
    assert seen_in([host.step()]) == {rules.PORT_SCAN_OUTBOUND, rules.FAILED_CONNECTIONS}


def test_losing_capture_withdraws_what_only_capture_could_see():
    host = Host()
    host.run(10)
    refuse(host, 30)
    assert rules.FAILED_CONNECTIONS in seen_in([host.step()])
    host.headers = False
    last = host.run(60)[-1]
    assert last.watched_since(rules.FAILED_CONNECTIONS, "host") is None   # found in headers, now gone
    assert last.watched_since(rules.FAILED_CONNECTIONS, rules.SEVERAL) is None
    assert last.watched_since(rules.PORT_SCAN_INBOUND, OTHER) is None
    assert last.watched_since(rules.HOST_SWEEP, "port 22") is not None    # the table covers it
    host.headers = True
    assert host.step().watched_since(rules.FAILED_CONNECTIONS, "host") == host.now


def test_table_finding_one_host_says_nothing_about_another():
    host = Host()
    host.run(10)
    scan_out(host, range(1, 40))
    assert seen_in([host.step()]) == {rules.PORT_SCAN_OUTBOUND}
    host.headers = False
    host.run(90)
    other = host.open + [conn(50_500 + p, rip="198.51.100.99", rport=p) for p in range(1, 30)]
    last = host.run(5, connections=other)[-1]
    assert last.findings[0].source == "198.51.100.99"
    assert last.watched_since(rules.PORT_SCAN_OUTBOUND, OTHER) is None
    assert last.watched_since(rules.PORT_SCAN_OUTBOUND, "198.51.100.99") is not None
    assert last.watched_since(rules.PORT_SCAN_OUTBOUND, rules.SEVERAL) is None


def test_detector_remembers_longer_than_unchecked_alerts_stay_open():
    """Otherwise such an alert would close as if it had been checked."""
    host = Host()
    host.run(10)
    scan_out(host, range(1, 40))
    host.step()
    host.headers = False
    for _ in range(int(UNCHECKED_EXPIRES_SECONDS / 20) + 5):
        host.now += 15
        last = host.step()
    assert last.watched_since(rules.PORT_SCAN_OUTBOUND, OTHER) is None


def test_headers_stop_mattering_once_the_table_sees_the_same_scan():
    host = Host()
    host.run(10)
    scan_out(host, range(1, 40))
    host.step()
    host.headers = False
    scan = host.open + [conn(51_000 + p, rport=p) for p in range(1, 30)]
    last = host.run(60, connections=scan)[-1]
    assert last.watched_since(rules.PORT_SCAN_OUTBOUND, OTHER) is not None


def test_a_finished_scan_does_not_return_as_failures():
    """Windows gives up after about 20 s; the scan and its failures end together."""
    host = Host(headers=False)
    host.run(30)
    waiting = host.open + [conn(50_000 + p, rport=p, state="SYN_SENT") for p in range(1, 31)]
    during = host.run(20, connections=waiting)
    after = host.run(120)
    assert seen_in(during + after) == {rules.PORT_SCAN_OUTBOUND}


def test_a_refused_sweep_is_one_alert():
    host = Host()
    host.run(10)
    for n in range(30):
        host.tcp.record(TcpEvent("SYN", ME, f"198.51.100.{n}", 50_000 + n, 22), host.now)
        host.tcp.record(TcpEvent("REFUSED", f"198.51.100.{n}", ME, 22, 50_000 + n), host.now)
    assert seen_in([host.step()]) == {rules.HOST_SWEEP}


def test_old_protocol_window_is_not_current_telemetry():
    detector = ThreatDetector(activity())
    window = SimpleNamespace(status="LIVE", window_id=1, timestamp=T0 - 60, window_duration_seconds=2.0,
                             icmp_packets=0, dns_packets=0)
    assert detector.observe(protocol_window=window, now=T0).available_since == {}


@pytest.mark.parametrize("jump", [8 * 3600, -3600])
def test_sleep_or_clock_change_restarts_the_quiet_period(jump):
    host = Host()
    before = host.run(60)[-1].available_since[rules.UPLOAD_SURGE]
    host.now += jump
    after = host.step().available_since[rules.UPLOAD_SURGE]
    assert before != after == host.now
    assert len(host.detector._rates["upload"]) == 1


def test_detection_works_after_the_clock_is_set_back():
    host = Host(headers=False)
    host.run(60)
    host.now -= 3600
    host.run(10)
    scan = host.open + [conn(50_000 + p, rport=p) for p in range(1, 30)]
    assert rules.PORT_SCAN_OUTBOUND in seen_in(host.run(5, connections=scan))


# ─── Alert lifecycle ─────────────────────────────────────────────────────────

def finding(severity="MEDIUM", source=OTHER, observed=20.0, escalates=True, kind=rules.PORT_SCAN_INBOUND):
    return Finding(kind, source, severity, "Possible port scan", "distinct_ports", observed, 15.0,
                   (("Ports tried", "1, 2, 3"),), escalates)


def report(*findings, since=T0):
    return ThreatReport(list(findings), {t: since for t in THREAT_TYPES})


def test_threat_alert_lifecycle(db):
    service = AlertService()
    for step in range(5):
        service.apply_threat_report(report(finding()), T0 + step * 5)
    [alert] = db.query(AlertModel).all()
    assert (alert.status, alert.severity, alert.occurrence_count) == ("OPEN", "MEDIUM", 5)

    alert_repo.acknowledge_alert(db, alert.alert_id, T0 + 30, "ack")
    service.apply_threat_report(report(finding()), T0 + 35)
    db.refresh(alert)
    assert alert.status == "ACKNOWLEDGED"

    service.apply_threat_report(report(), T0 + 100)  # quiet, but not for long enough
    db.refresh(alert)
    assert alert.status == "ACKNOWLEDGED"
    service.apply_threat_report(report(), T0 + 35 + settings.THREAT_CLEAR_SECONDS)
    db.refresh(alert)
    assert alert.status == "RESOLVED"
    assert alert.last_seen_at == T0 + 35  # when it was last seen, not when it cleared


def test_a_new_occurrence_after_resolution_is_a_new_alert(db):
    service = AlertService()
    service.apply_threat_report(report(finding()), T0)
    service.apply_threat_report(report(), T0 + 500)
    service.apply_threat_report(report(finding()), T0 + 600)
    assert [a.status for a in db.query(AlertModel).order_by(AlertModel.id)] == ["RESOLVED", "OPEN"]


def test_persistence_raises_severity_and_it_never_drops(db):
    service = AlertService()

    def severity_after(seconds, start):
        for t in range(start, seconds + 1, 5):
            service.apply_threat_report(report(finding()), T0 + t)
        db.expire_all()
        return db.query(AlertModel).one().severity

    assert severity_after(295, 0) == "MEDIUM"
    assert severity_after(300, 300) == "WARNING"
    service.apply_threat_report(report(finding(observed=16.0)), T0 + 305)
    db.expire_all()
    assert db.query(AlertModel).one().severity == "WARNING"


def test_fixed_severity_does_not_rise_with_time(db):
    service = AlertService()
    low = finding("INFO", escalates=False)
    for t in range(0, 1_000, 60):
        service.apply_threat_report(report(low), T0 + t)
    assert db.query(AlertModel).one().severity == "INFO"


def test_losing_telemetry_does_not_clear_an_alert(db):
    service = AlertService()

    def status():
        db.expire_all()
        return db.query(AlertModel).one().status

    service.apply_threat_report(report(finding()), T0)
    service.apply_threat_report(ThreatReport(), T0 + 9_999)
    assert status() == "OPEN"
    # Capture is back, but quiet time only counts from then on.
    service.apply_threat_report(report(since=T0 + 9_990), T0 + 10_000)
    assert status() == "OPEN"
    service.apply_threat_report(report(since=T0 + 9_990), T0 + 9_990 + settings.THREAT_CLEAR_SECONDS)
    assert status() == "RESOLVED"


def test_old_open_alert_is_closed_not_continued(db):
    """The PC was off for hours: a new sighting is a new event at its own severity."""
    service = AlertService()
    service.apply_threat_report(report(finding()), T0)
    service.apply_threat_report(report(finding(), since=T0 + 30_000), T0 + 30_000)
    old, new = db.query(AlertModel).order_by(AlertModel.id)
    assert (old.status, old.last_seen_at) == ("RESOLVED", T0)
    assert (new.status, new.severity) == ("OPEN", "MEDIUM")


def test_alert_clears_after_the_clock_is_set_back(db):
    service = AlertService()
    service.apply_threat_report(report(finding()), T0)
    back = T0 - 3600
    service.apply_threat_report(report(since=back), back + 60)
    db.expire_all()
    assert db.query(AlertModel).one().status == "OPEN"
    service.apply_threat_report(report(since=back), back + settings.THREAT_CLEAR_SECONDS)
    db.expire_all()
    assert db.query(AlertModel).one().status == "RESOLVED"


def test_rotating_fake_addresses_cannot_fill_the_table(db):
    service = AlertService()
    for step in range(360):  # half an hour, four new addresses every 5 s
        service.apply_threat_report(
            report(*(finding(source=f"10.0.{step}.{n}") for n in range(4))), T0 + step * 5)
    rows = db.query(AlertModel).all()
    assert len(rows) == 11  # ten by address, then one shared
    shared = next(a for a in rows if a.source == rules.SEVERAL)
    assert shared.status == "OPEN" and shared.occurrence_count > 300
    # An hour later there is room for individual addresses again.
    service.apply_threat_report(report(finding(source="10.9.9.9")), T0 + 2 * 3600)
    assert db.query(AlertModel).filter(AlertModel.source == "10.9.9.9").count() == 1


def spend_budget(service, start=T0):
    service.apply_threat_report(report(*(finding(source=f"10.0.0.{n}") for n in range(10))), start)


def test_a_weak_decoy_cannot_hide_a_strong_scan(db):
    service = AlertService()
    spend_budget(service)
    decoy = finding(source="1.1.1.1", observed=15.0)
    strong = finding("WARNING", source="203.0.113.200", observed=200.0)
    for step in range(3):
        service.apply_threat_report(report(decoy, strong), T0 + 5 + step * 5)
    shared = db.query(AlertModel).filter(AlertModel.source == rules.SEVERAL).one()
    assert (shared.severity, shared.observed_value, shared.occurrence_count) == ("WARNING", 200.0, 3)
    assert "203.0.113.200 (200)" in dict((e["label"], e["value"]) for e in load_evidence(shared.evidence))["Most active"]


def test_a_stronger_source_reopens_an_acknowledged_shared_alert(db):
    service = AlertService()
    spend_budget(service)
    service.apply_threat_report(report(finding(source="10.1.1.1")), T0 + 5)
    shared = db.query(AlertModel).filter(AlertModel.source == rules.SEVERAL).one()
    alert_repo.acknowledge_alert(db, shared.alert_id, T0 + 6, "t")
    service.apply_threat_report(report(finding(source="10.1.1.2")), T0 + 10)
    db.refresh(shared)
    assert shared.status == "ACKNOWLEDGED"
    service.apply_threat_report(report(finding("WARNING", source="10.1.1.3", observed=99.0)), T0 + 15)
    db.refresh(shared)
    assert (shared.status, shared.severity) == ("OPEN", "WARNING")


def test_alerts_about_this_pc_are_never_shared(db):
    service = AlertService()
    for hour_part in range(12):
        service.apply_threat_report(
            report(finding(source="host", kind=rules.UPLOAD_SURGE)), T0 + hour_part * 200)
    assert {a.source for a in db.query(AlertModel)} == {"host"}
    assert db.query(AlertModel).count() == 12


def test_unchecked_alert_expires_after_a_day_and_says_so(db):
    service = AlertService()
    service.apply_threat_report(report(finding()), T0)
    service.apply_threat_report(ThreatReport(), T0 + 86_000)
    db.expire_all()
    assert db.query(AlertModel).one().status == "OPEN"
    service.apply_threat_report(ThreatReport(), T0 + 86_400)
    db.expire_all()
    alert = db.query(AlertModel).one()
    assert alert.status == "RESOLVED"
    assert "Closed unchecked" in alert.message


def test_captured_packets_become_an_alert_through_the_storage_loop(db, monkeypatch):
    """The whole path: header, capture callback, detector, alert row."""
    from backend.collectors.packets import packet_collector
    from backend.services import storage_service
    from backend.services.protocol_service import protocol_service

    detector = storage_service.threat_detector
    monkeypatch.setattr(detector.tcp_activity, "_local_addresses", lambda: {ME})
    monkeypatch.setattr(detector, "_last_evaluation", 0.0)
    monkeypatch.setattr(protocol_service, "get_current", lambda: SimpleNamespace(
        status="LIVE", window_id="w", timestamp=time.time(), window_duration_seconds=2.0,
        icmp_packets=0, dns_packets=0))
    for port in range(1, 30):
        packet_collector.record_packet(parse_raw_ip_packet(ipv4(SYN, dport=port)))
    storage_service.storage_worker._persist_and_broadcast_tick()
    alert = db.query(AlertModel).filter(AlertModel.type == rules.PORT_SCAN_INBOUND).one()
    assert (alert.source, alert.severity) == (OTHER, "MEDIUM")


def test_a_failing_callback_does_not_stop_capture():
    collector = PacketCollector()
    collector.register_tcp_callback(lambda _: 1 / 0)
    collector.record_packet(parse_raw_ip_packet(ipv4(SYN)))
    assert collector.finalize_current_window().total_packets == 1


def test_old_loss_limits_are_called_out_at_startup(monkeypatch, caplog):
    from backend.main import warn_about_weak_configuration

    warn_about_weak_configuration()
    assert "Packet-loss limits" not in caplog.text
    monkeypatch.setattr(settings, "ALERT_PACKET_LOSS_WARNING", 5.0)
    warn_about_weak_configuration()
    assert "Packet-loss limits" in caplog.text


def test_threat_reports_leave_other_alerts_alone(db):
    service = AlertService()
    service._open_or_update(db, finding(kind="CPU_HIGH", source="host"), T0, "t")
    service.apply_threat_report(report(), T0 + 99_999)
    db.expire_all()
    assert db.query(AlertModel).one().status == "OPEN"


def test_packet_loss_runs_through_the_alert_service(db):
    from backend.tests.test_phase8_alerts import create_mock_snapshots

    service = AlertService()

    def tick(received, repeats=3):
        sys_snap, net_snap, _ = create_mock_snapshots()
        snap = probe(received)
        for _ in range(repeats):  # the loop sees each probe more than once
            service.evaluate_tick(sys_snap, net_snap, snap)

    for received in [4] * 9 + [3, 4, 4]:
        tick(received)
    assert db.query(AlertModel).count() == 0
    for received in [2, 2, 2]:
        tick(received)
    [alert] = db.query(AlertModel).all()
    assert (alert.type, alert.severity, alert.status) == (PACKET_LOSS, "WARNING", "OPEN")
    assert alert.occurrence_count <= 3  # probes, not loop passes
    for _ in range(14):
        tick(4)
    db.refresh(alert)
    assert alert.status == "RESOLVED"
    assert db.query(AlertModel).count() == 1


# ─── Storage, API and settings ───────────────────────────────────────────────

def test_migration_adds_evidence_and_keeps_existing_alerts(tmp_path):
    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE alerts (id INTEGER PRIMARY KEY, message TEXT)")
    old.execute("INSERT INTO alerts VALUES (1, 'kept')")
    old.commit()
    old.close()
    run_migrations(path)
    run_migrations(path)  # safe to repeat
    new = sqlite3.connect(path)
    assert new.execute("SELECT id, message, evidence FROM alerts").fetchall() == [(1, "kept", None)]
    new.close()


def test_unreadable_evidence_does_not_hide_the_alert():
    assert load_evidence("not json") == []
    assert load_evidence(None) == []
    assert load_evidence(dump_evidence([("a", "b")])) == [{"label": "a", "value": "b"}]


def test_every_threat_type_is_explained():
    for alert_type in THREAT_TYPES:
        info = describe(alert_type)
        assert info.category == "threat"
        assert info.explanation and info.common_causes
    assert set(types_in("threat")) == set(THREAT_TYPES)
    assert set(CATEGORIES) == {"threat", "connectivity", "host", "monitoring"}
    assert describe("SOMETHING_NEW").title == "Something new"


@pytest.fixture
def api(db):
    service = AlertService()
    now = time.time()
    service.apply_threat_report(report(finding()), now)
    service._open_or_update(db, finding("CRITICAL", kind=PACKET_LOSS, source=TARGET), now - 86_400, "t")
    service._open_or_update(db, finding("WARNING", kind="CPU_HIGH", source="host"), now - 90 * 86_400, "t")
    return TestClient(app, headers={"X-NetWatch-Key": KEY})


def test_alert_api_explains_and_filters(api):
    [alert] = api.get("/api/alerts?category=threat").json()["items"]
    assert alert["title"] == "Possible inbound port scan"
    assert alert["evidence"] == [{"label": "Ports tried", "value": "1, 2, 3"}]
    assert alert["explanation"] and alert["common_causes"]
    assert api.get("/api/alerts?severity=MEDIUM").json()["count"] == 1
    assert api.get("/api/alerts").json()["count"] == 3
    assert api.get("/api/alerts?category=nonsense").status_code == 422
    summary = api.get("/api/alerts/summary").json()
    assert (summary["medium_count"], summary["total_active"]) == (1, 3)


def test_alert_trend_covers_quiet_days(api):
    body = api.get("/api/alerts/trend?days=7").json()
    assert len(body["items"]) == 7
    assert body["items"][-1]["medium"] == 1
    assert body["items"][-2]["critical"] == 1
    assert sum(d["critical"] + d["warning"] + d["medium"] + d["info"] for d in body["items"]) == 2
    assert api.get("/api/alerts/trend?days=0").status_code == 422


def test_trend_needs_sign_in(api):
    assert TestClient(app).get("/api/alerts/trend").status_code == 401


def test_settings_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("THREAT_SCAN_PORTS", "40")
    monkeypatch.setenv("THREAT_UPLOAD_MBPS", "2.5")
    monkeypatch.setenv("THREAT_DNS_PER_SECOND", "")
    monkeypatch.setenv("THREAT_WEB_PORTS", "443, 8443")
    monkeypatch.setenv("THREAT_IGNORE_HOSTS", f" {OTHER} ,")
    monkeypatch.setenv("THREAT_CLEAR_SECONDS", "3")
    loaded = Settings()
    assert loaded.THREAT_CLEAR_SECONDS == 30.0
    assert (loaded.THREAT_SCAN_PORTS, loaded.THREAT_UPLOAD_MBPS, loaded.THREAT_DNS_PER_SECOND) == (40, 2.5, 200.0)
    assert loaded.THREAT_WEB_PORTS == {443, 8443}
    assert loaded.THREAT_IGNORE_HOSTS == {OTHER}
    monkeypatch.setenv("THREAT_SCAN_PORTS", "0")
    with pytest.raises(ValueError, match="THREAT_SCAN_PORTS"):
        Settings()


def test_a_failing_rule_does_not_stop_telemetry(monkeypatch):
    from backend.services import storage_service

    def broken(**_):
        raise RuntimeError("rule bug")

    monkeypatch.setattr(storage_service.threat_detector, "observe", broken)
    storage_service.storage_worker._evaluate_threats(None)  # logs, does not raise


def test_evidence_is_stored_as_json(db):
    AlertService().apply_threat_report(report(finding()), T0)
    assert json.loads(db.query(AlertModel).one().evidence) == [{"label": "Ports tried", "value": "1, 2, 3"}]
