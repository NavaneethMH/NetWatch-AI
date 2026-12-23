"""Failures must be visible, contained and recoverable.

Covers the storage loop, the collectors, worker restarts, start and stop, migrations
and retention. Everything runs on temporary databases with made-up readings.
"""
import asyncio
import sqlite3
import subprocess
import threading
import time
from types import SimpleNamespace

import psutil
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from backend import main
from backend.api import health
from backend.api import websocket as websocket_module
from backend.collectors import latency as latency_module
from backend.collectors import packets as packets_module
from backend.collectors.connections import ConnectionCollector
from backend.collectors.latency import LatencyCollector
from backend.collectors.network import NetworkCollector
from backend.collectors.packets import PacketCollector
from backend.collectors.system import SystemCollector
from backend.core.config import settings
from backend.core.instance_lock import AlreadyRunningError, InstanceLock, lock_path
from backend.database import migrations
from backend.database.models import (
    InterfaceMetricModel, LatencyMetricModel, NetworkMetricModel, ProtocolMetricModel, SystemMetricModel,
)
from backend.database.session import Base, SessionLocal, engine
from backend.services import connection_service as connection_module
from backend.services import storage_service
from backend.database.alert_repository import alert_repo
from backend.services.alert_service import AlertService
from backend.services.broadcaster import broadcaster
from backend.services.connection_service import ConnectionService
from backend.services.device_service import device_service
from backend.services.health_score_service import health_score_service
from backend.services.protocol_service import ProtocolAnalyticsService
from backend.services.storage_service import TelemetryStorageWorker
from backend.services.supervisor import WorkerSupervisor

AUTH = {"X-NetWatch-Key": settings.API_KEY}
client = TestClient(main.app)


def wait_until(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return False


# ─── Storage loop ────────────────────────────────────────────────────────────

@pytest.fixture
def sent(monkeypatch):
    """Payloads the storage worker hands to the live stream."""
    payloads = []
    monkeypatch.setattr(storage_service.broadcaster, "broadcast_sync", payloads.append)
    return payloads


def _database_down(*_args):
    raise sqlite3.OperationalError("database is locked")


def test_live_readings_continue_while_the_database_fails(sent, monkeypatch):
    worker = TelemetryStorageWorker()
    monkeypatch.setattr(worker, "_store_sample", _database_down)
    evaluated = []
    monkeypatch.setattr(storage_service.alert_service, "evaluate_tick", lambda *a: evaluated.append(a))

    with pytest.raises(sqlite3.OperationalError):
        worker._persist_and_broadcast_tick()

    assert len(sent) == 1
    assert sent[0]["storage_ok"] is False
    assert sent[0]["system"]["memory"]["total_bytes"] > 0
    assert sent[0]["alerts_summary"] == storage_service.alert_service.last_summary.model_dump()
    assert evaluated == [], "alerts cannot be judged without the database"


def test_a_locked_database_does_not_freeze_the_live_view(sent):
    other = sqlite3.connect(engine.url.database, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    try:
        started = time.monotonic()
        with pytest.raises(OperationalError):
            TelemetryStorageWorker()._persist_and_broadcast_tick()
        took = time.monotonic() - started
    finally:
        other.execute("ROLLBACK")
        other.close()
    assert len(sent) == 1
    assert took < 4.0, "the dashboard calls data delayed after 4.5 s"
    with engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA busy_timeout").scalar() == 10_000, "others still wait"


def test_sample_held_up_by_the_database_says_its_age(sent, monkeypatch):
    worker = TelemetryStorageWorker()

    def slow(*_args):
        time.sleep(0.3)
        _database_down()

    monkeypatch.setattr(worker, "_store_sample", slow)
    with pytest.raises(sqlite3.OperationalError):
        worker._persist_and_broadcast_tick()
    assert sent[0]["age_seconds"] >= 0.3


def test_payload_says_when_storage_works(sent):
    TelemetryStorageWorker()._persist_and_broadcast_tick()
    assert sent[0]["storage_ok"] is True


def test_storage_failure_makes_the_server_not_ready(sent, monkeypatch):
    worker = TelemetryStorageWorker(interval=0.01)
    monkeypatch.setattr(worker, "_store_sample", _database_down)
    monkeypatch.setattr(health, "storage_worker", worker)
    worker._is_running = True
    worker._started_mono = time.monotonic() - 60
    worker._thread = threading.Thread(target=worker._run_loop, daemon=True)
    worker._thread.start()
    try:
        assert wait_until(lambda: len(sent) >= 2), "the loop must survive a failed write"
        assert client.get("/api/health/ready").status_code == 503
        assert client.get("/api/health").status_code == 200
    finally:
        worker.stop()


def test_a_long_outage_is_not_logged_every_tick(monkeypatch, caplog):
    worker = TelemetryStorageWorker(interval=0.0)
    ticks = []

    def broken():
        ticks.append(1)
        if len(ticks) == 3:
            worker._stop_event.set()
        _database_down()

    monkeypatch.setattr(worker, "_persist_and_broadcast_tick", broken)
    worker._run_loop()
    assert len(ticks) == 3
    assert sum("Error in tick" in r.message for r in caplog.records) == 1


# ─── Retention ───────────────────────────────────────────────────────────────

TELEMETRY = (SystemMetricModel, NetworkMetricModel, InterfaceMetricModel, LatencyMetricModel, ProtocolMetricModel)


@pytest.fixture
def telemetry_rows():
    def clear():
        with SessionLocal() as db:
            for model in TELEMETRY:
                db.query(model).delete()
            db.commit()

    clear()
    counters = dict(bytes_recv=0, bytes_sent=0, packets_recv=0, packets_sent=0)
    now = time.time()
    with SessionLocal() as db:
        for i in range(12):
            # Eight rows are past the limit, four are within it.
            stamp = dict(timestamp=now - (30 if i < 8 else 1) * 86400, timestamp_utc="synthetic")
            db.add_all([
                SystemMetricModel(sample_id=f"s{i}", **stamp),
                NetworkMetricModel(sample_id=f"n{i}", **stamp, **counters),
                InterfaceMetricModel(sample_id=f"i{i}", interface_name="eth0", **stamp, **counters),
                LatencyMetricModel(probe_id=f"l{i}", target="192.0.2.1", **stamp),
                ProtocolMetricModel(window_id=f"p{i}", **stamp),
            ])
        db.commit()
    yield
    clear()


def _counts():
    with SessionLocal() as db:
        return [db.query(model).count() for model in TELEMETRY]


def test_cleanup_removes_only_expired_rows(telemetry_rows, monkeypatch):
    monkeypatch.setattr(storage_service, "_CLEANUP_BATCH", 3)
    assert TelemetryStorageWorker()._run_retention_cleanup() is True
    assert _counts() == [4] * 5


def test_cleanup_out_of_time_continues_on_the_next_tick(telemetry_rows, monkeypatch):
    worker = TelemetryStorageWorker()
    monkeypatch.setattr(storage_service, "_CLEANUP_BUDGET_SECONDS", -1.0)
    worker._cleanup_if_due(force=True)
    assert _counts() == [12] * 5
    monkeypatch.setattr(storage_service, "_CLEANUP_BUDGET_SECONDS", 60.0)
    worker._cleanup_if_due()
    assert _counts() == [4] * 5
    worker._cleanup_if_due()  # finished, so not due again for an hour
    assert time.monotonic() - worker._last_cleanup_mono < 60


def test_cleanup_gives_way_to_shutdown(telemetry_rows):
    worker = TelemetryStorageWorker()
    worker._stop_event.set()
    assert worker._run_retention_cleanup() is False
    assert _counts() == [12] * 5


# ─── Supervisor ──────────────────────────────────────────────────────────────

class FakeWorker:
    def __init__(self, fail_restart=False):
        self._is_running = False
        self._thread = None
        self.fail_restart = fail_restart
        self.release = threading.Event()

    def start(self):
        if self._is_running:
            return
        if self.fail_restart:
            raise RuntimeError("no")
        self._is_running = True
        self._thread = threading.Thread(target=self.release.wait, daemon=True)
        self._thread.start()

    def die(self):
        self.release.set()
        self._thread.join()
        self.release.clear()


def test_supervisor_restarts_a_dead_worker_and_counts_it():
    worker = FakeWorker()
    worker.start()
    supervisor = WorkerSupervisor({"w": worker})
    supervisor.check()
    assert supervisor.restarts == {}
    worker.die()
    supervisor.check()
    assert worker._thread.is_alive()
    assert supervisor.restarts == {"w": 1}
    worker.release.set()


def test_supervisor_leaves_stopped_workers_alone():
    worker = FakeWorker()
    WorkerSupervisor({"w": worker}).check()
    assert worker._thread is None
    worker.start()
    worker.die()
    worker._is_running = False  # what stop() does
    WorkerSupervisor({"w": worker}).check()
    assert not worker._thread.is_alive()


def test_supervisor_keeps_trying_and_still_checks_the_others():
    broken, healthy = FakeWorker(), FakeWorker()
    for worker in (broken, healthy):
        worker.start()
        worker.die()
    broken.fail_restart = True
    supervisor = WorkerSupervisor({"broken": broken, "healthy": healthy})
    supervisor.check()
    assert healthy._thread.is_alive()
    assert broken._is_running, "still wanted, so health reports it as failed"
    broken.fail_restart = False
    supervisor.check()
    assert broken._thread.is_alive()
    broken.release.set()
    healthy.release.set()


def test_supervisor_undoes_a_restart_that_outlasts_shutdown():
    class SlowStart(FakeWorker):
        stopped = False

        def start(self):
            if self._thread is not None:
                supervisor._stop_event.set()  # shutdown begins meanwhile
            super().start()

        def stop(self):
            self.stopped = True
            self._is_running = False
            self.release.set()

    worker = SlowStart()
    supervisor = WorkerSupervisor({"w": worker})
    worker.start()
    worker.die()
    supervisor.check()
    assert worker.stopped


def test_every_background_worker_is_supervised():
    assert set(health.supervisor._workers.values()) == {
        health.system_collector, health.network_collector,
        main.storage_worker, main.latency_collector, main.device_discovery,
        main.connection_collector, main.packet_collector,
    }


def test_supervisor_restarts_nothing_once_stopped():
    worker = FakeWorker()
    worker.start()
    worker.die()
    supervisor = WorkerSupervisor({"w": worker}, interval=0.01)
    supervisor.stop()
    supervisor.check()
    assert not worker._thread.is_alive()


# ─── Collectors ──────────────────────────────────────────────────────────────

def test_failed_connection_scan_is_not_published_as_no_connections(monkeypatch):
    collector = ConnectionCollector(interval=5.0)
    service = ConnectionService(register_with_collector=False)
    monkeypatch.setattr(connection_module, "connection_collector", collector)
    collector.register_callback(service.update_connections)
    collector._execute_cycle()
    assert service.get_summary().status == "LIVE"
    before = service.get_summary().total

    def denied(kind):
        raise psutil.AccessDenied()

    monkeypatch.setattr(psutil, "net_connections", denied)
    collector._execute_cycle()
    assert service.get_summary().total == before
    service._last_scan_mono -= 60
    summary = service.get_summary()
    assert summary.status == "STALE"
    assert "denied" in summary.error


def test_connection_scans_recover(monkeypatch):
    collector = ConnectionCollector()
    collector.last_error = "earlier failure"
    batches = []
    collector.register_callback(lambda *batch: batches.append(batch))
    monkeypatch.setattr(psutil, "net_connections", lambda kind: [])
    collector._execute_cycle()
    assert collector.last_error is None
    assert len(batches) == 1, "a host without connections is a valid result"


def test_old_network_rate_is_not_shown_as_current(monkeypatch):
    collector = NetworkCollector(sample_interval=3600)
    assert wait_until(lambda: collector._interfaces_throughput)
    with collector._lock:
        collector._is_ready, collector._last_status = True, "LIVE"
        collector._download_mbps = collector._upload_mbps = 5.0
        collector._last_read_mono = time.monotonic()
        collector.sample_interval = 1.0
    assert collector.collect().download_mbps == 5.0

    def unreadable(pernic):
        raise OSError("no counters")

    monkeypatch.setattr(psutil, "net_io_counters", unreadable)
    collector._last_read_mono -= 60
    collector._sample_once()
    snapshot = collector.collect()
    assert snapshot.status == "STALE"
    assert snapshot.download_mbps is None and snapshot.upload_mbps is None
    assert all(i.download_mbps is None for i in snapshot.interfaces)


def _snapshots(network_status):
    network = NetworkCollector(sample_interval=3600).collect().model_copy(
        update={"status": network_status, "download_mbps": None, "upload_mbps": None})
    return SystemCollector().collect(), network, LatencyCollector().collect()


def test_unreadable_network_counters_lower_the_score_and_raise_an_alert():
    live, stale = (health_score_service.calculate_score(*_snapshots(s)).score for s in ("LIVE", "STALE"))
    assert stale == live - 10

    def active():
        with SessionLocal() as db:
            return alert_repo.get_active_alert(db, "NETWORK_COLLECTOR_DEGRADED", "network_collector")

    service = AlertService()
    for _ in range(settings.ALERT_CONSECUTIVE_SAMPLES):
        service.evaluate_tick(*_snapshots("STALE"))
    assert active() is not None
    for _ in range(settings.ALERT_RESOLVE_CONSECUTIVE_SAMPLES):
        service.evaluate_tick(*_snapshots("LIVE"))
    assert active() is None


def test_unreadable_memory_and_disk_are_unknown_not_zero(monkeypatch):
    def broken(*_):
        raise OSError("unavailable")

    monkeypatch.setattr(psutil, "virtual_memory", broken)
    monkeypatch.setattr(psutil, "disk_usage", broken)
    snapshot = SystemCollector().collect()
    assert snapshot.memory.usage_percent is None
    assert snapshot.disk.usage_percent is None
    assert snapshot.collector_status == "DEGRADED"


def test_stuck_cpu_sampler_is_reported():
    collector = SystemCollector()
    collector._cpu_primed, collector._last_cpu_percent = True, 12.0
    collector._last_sample_mono = time.monotonic() - 60
    snapshot = collector.collect()
    assert snapshot.cpu.usage_percent is None and not snapshot.cpu.is_ready
    assert any(field.startswith("cpu") for field in snapshot.unavailable_fields)


ENGLISH = """Pinging 192.0.2.1 with 32 bytes of data:
Reply from 192.0.2.1: bytes=32 time=10ms TTL=55
Reply from 192.0.2.1: bytes=32 time<1ms TTL=55
Request timed out.
Reply from 192.0.2.1: bytes=32 time=21ms TTL=55

Ping statistics for 192.0.2.1:
    Packets: Sent = 4, Received = 3, Lost = 1 (25% loss),
Approximate round trip times in milli-seconds:
    Minimum = 0ms, Maximum = 21ms, Average = 10ms
"""
GERMAN = """Antwort von 192.0.2.1: Bytes=32 Zeit=10ms TTL=55
Antwort von 192.0.2.1: Bytes=32 Zeit=12ms TTL=55
Antwort von 192.0.2.1: Bytes=32 Zeit=14ms TTL=55
Antwort von 192.0.2.1: Bytes=32 Zeit=12ms TTL=55
    Pakete: Gesendet = 4, Empfangen = 4, Verloren = 0 (0% Verlust),
    Minimum = 10ms, Maximum = 14ms, Mittelwert = 12ms
"""
FRENCH = """Réponse de 192.0.2.1 : octets=32 temps=12 ms TTL=55
Réponse de 192.0.2.1 : octets=32 temps<1ms TTL=55
Réponse de 192.0.2.1 : octets=32 temps=12 ms TTL=55
Réponse de 192.0.2.1 : octets=32 temps=12 ms TTL=55
    Minimum = 1ms, Maximum = 12ms, Moyenne = 9ms
"""
RUSSIAN = """Ответ от 192.0.2.1: число байт=32 время=10мс TTL=55
Ответ от 192.0.2.1: число байт=32 время=12мс TTL=55
Ответ от 192.0.2.1: число байт=32 время=14мс TTL=55
Ответ от 192.0.2.1: число байт=32 время<1мс TTL=55
    Минимальное = 1мсек, Максимальное = 14 мсек, Среднее = 9 мсек
"""
# The router answers for a target it cannot reach. Windows counts these as received.
ROUTER_ANSWERS = """Reply from 192.168.1.1: Destination host unreachable.
Reply from 192.168.1.1: Destination host unreachable.
Reply from 192.168.1.1: Destination host unreachable.
Reply from 192.168.1.1: Destination host unreachable.
    Packets: Sent = 4, Received = 4, Lost = 0 (0% loss),
"""


@pytest.mark.parametrize("output, status, loss, average", [
    (ENGLISH, "PARTIAL", 25.0, 10.0),
    (GERMAN, "LIVE", 0.0, 12.0),
    (FRENCH, "LIVE", 0.0, 9.0),
    (RUSSIAN, "LIVE", 0.0, 9.0),
    (ROUTER_ANSWERS, "UNREACHABLE", 100.0, None),
    ("Ping request could not find host nowhere.invalid.", "UNREACHABLE", 100.0, None),
])
def test_windows_ping_output(monkeypatch, output, status, loss, average):
    monkeypatch.setattr(latency_module, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=output))
    collector = LatencyCollector()
    collector.count = 4
    collector._sample()
    snapshot = collector.collect()
    assert (snapshot.status, snapshot.packet_loss_percent, snapshot.latency_avg_ms) == (status, loss, average)


class FakeRawSocket:
    """Delivers nothing, like an adapter that is no longer in use."""

    def __init__(self, error=None):
        self.error, self.closed = error, False

    def recvfrom(self, _size):
        if self.error:
            raise self.error
        time.sleep(0.001)
        raise TimeoutError

    def ioctl(self, *_):
        pass

    def close(self):
        self.closed = True


@pytest.fixture
def capture(monkeypatch):
    collector = PacketCollector(window_seconds=0.01)
    collector.windows = []
    collector.register_callback(collector.windows.append)
    monkeypatch.setattr(packets_module.socket, "SIO_RCVALL", 0, raising=False)
    monkeypatch.setattr(packets_module.socket, "RCVALL_OFF", 0, raising=False)
    yield collector
    collector.stop()


def test_capture_follows_a_network_change(capture, monkeypatch):
    monkeypatch.setattr(packets_module, "_INTERFACE_CHECK_SECONDS", 0.0)
    address = ["192.0.2.10"]
    opened = []

    def open_socket(host_ip):
        opened.append((host_ip, FakeRawSocket()))
        return opened[-1][1]

    monkeypatch.setattr(capture, "_detect_active_interface", lambda: ("Wi-Fi", address[0]))
    monkeypatch.setattr(capture, "_try_open_raw_socket", open_socket)
    capture.start()
    assert wait_until(lambda: len(capture.windows) >= 2)
    assert len(opened) == 1, "an unchanged address must not interrupt the capture"
    address[0] = "198.51.100.7"
    assert wait_until(lambda: len(opened) == 2)
    assert opened[1][0] == "198.51.100.7"
    assert opened[0][1].closed


def test_capture_reports_an_error_and_starts_again(capture, monkeypatch):
    sockets = [FakeRawSocket(OSError("adapter removed")), FakeRawSocket()]
    monkeypatch.setattr(capture, "_detect_active_interface", lambda: ("Wi-Fi", "192.0.2.10"))
    monkeypatch.setattr(capture, "_try_open_raw_socket", lambda _ip: sockets.pop(0))
    capture.start()
    assert wait_until(lambda: {"ERROR", "LIVE"} <= {w.status for w in capture.windows})
    assert capture._thread.is_alive()


def test_capture_survives_a_failing_database_callback(capture, monkeypatch):
    calls = []

    def broken(window):
        calls.append(window)
        raise sqlite3.OperationalError("database is locked")

    capture.register_callback(broken)
    monkeypatch.setattr(capture, "_detect_active_interface", lambda: ("Wi-Fi", "192.0.2.10"))
    monkeypatch.setattr(capture, "_try_open_raw_socket", lambda _ip: FakeRawSocket())
    capture.start()
    assert wait_until(lambda: len(calls) >= 3)
    assert capture.status == "LIVE"


def test_npcap_read_errors_reopen_the_capture(capture, monkeypatch):
    monkeypatch.setattr(packets_module, "_MAX_READ_ERRORS", 3)

    class Broken:
        def recv_raw(self, _size):
            raise OSError("device gone")

        def close(self):
            pass

    with pytest.raises(RuntimeError, match="keeps failing"):
        capture._run_pcap_capture(Broken())


def test_old_protocol_window_is_stale(capture):
    service = ProtocolAnalyticsService(register_with_collector=False)
    assert service.get_summary().status == "WARMING_UP"
    capture.status = "LIVE"
    service.on_window_finalized(capture.finalize_current_window())
    assert service.get_summary().status == service.get_current().status == "LIVE"
    service._last_window_mono -= 120
    assert service.get_summary().status == service.get_current().status == "STALE"
    assert "No capture window" in service.get_summary().limitation_reason


def test_last_device_scan_time_is_the_real_one(monkeypatch):
    finished = SimpleNamespace(
        finished_utc="2026-01-02T03:04:05Z", duration_seconds=1.0, devices=[], interface="Wi-Fi",
        subnet=None, limitation=None, error=None, method="arp",
    )
    monkeypatch.setattr(device_service._collector, "_last_scan_result", finished)
    assert device_service.get_discovery_status().last_scan_utc == "2026-01-02T03:04:05Z"
    assert device_service.get_device_summary().last_scan_utc == "2026-01-02T03:04:05Z"


# ─── Health and the first WebSocket message ──────────────────────────────────

def test_health_reports_unreadable_network_counters(monkeypatch):
    monkeypatch.setattr(health.network_collector, "_last_read_mono", time.monotonic() - 600)
    monkeypatch.setattr(health.network_collector, "_thread", SimpleNamespace(is_alive=lambda: True))
    body = client.get("/api/health/detailed", headers=AUTH).json()
    assert body["details"]["workers"]["network"] == "stale"


def test_first_snapshot_is_not_built_on_the_event_loop(monkeypatch):
    built_on_loop = []

    def build():
        try:
            asyncio.get_running_loop()
            built_on_loop.append(True)
        except RuntimeError:
            built_on_loop.append(False)
        return {"type": "snapshot"}

    monkeypatch.setattr(broadcaster, "_latest_payload", None)
    monkeypatch.setattr(websocket_module, "_bootstrap_snapshot", build)
    with client.websocket_connect("/ws/telemetry", headers=AUTH) as ws:
        ws.receive_json()
    assert built_on_loop == [False]


def test_health_reports_a_stuck_collector(monkeypatch):
    alive = SimpleNamespace(is_alive=lambda: True)
    monkeypatch.setattr(health.latency_collector, "_is_running", True)
    monkeypatch.setattr(health.latency_collector, "_thread", alive)
    old = health.latency_collector._last_snapshot.model_copy(update={"timestamp": time.time() - 600})
    monkeypatch.setattr(health.latency_collector, "_last_snapshot", old)
    body = client.get("/api/health/detailed", headers=AUTH).json()
    assert body["details"]["workers"]["latency"] == "stale"
    assert body["status"] == "degraded"


def test_readiness_is_ok_only_while_samples_are_stored(monkeypatch):
    for status, code in (("LIVE", 200), ("WARMING_UP", 503), ("STALE", 503), ("STOPPED", 503)):
        monkeypatch.setattr(health.storage_worker, "telemetry_status", lambda status=status: status)
        response = client.get("/api/health/ready")
        assert response.status_code == code
        assert set(response.json()) == {"status"}, "a public probe gives no details"


def test_readiness_is_private_when_public_health_is_off(monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC_HEALTH", False)
    assert client.get("/api/health/ready").status_code == 401


def test_first_websocket_message_says_how_old_it_is(monkeypatch):
    monkeypatch.setattr(broadcaster, "_latest_payload", {"type": "telemetry", "sample_id": "x", "age_seconds": 10.0})
    monkeypatch.setattr(broadcaster, "_latest_mono", time.monotonic() - 120)
    with client.websocket_connect("/ws/telemetry", headers=AUTH) as ws:
        message = ws.receive_json()
    assert message["type"] == "snapshot"
    assert 129 < message["age_seconds"] < 140


# ─── Start and stop ──────────────────────────────────────────────────────────

class RecordingWorker:
    def __init__(self, name, log, fail_start=False, fail_stop=False):
        self.name, self.log, self.fail_start, self.fail_stop = name, log, fail_start, fail_stop

    def start(self):
        if self.fail_start:
            raise RuntimeError(f"{self.name} cannot start")
        self.log.append(f"start {self.name}")

    def stop(self):
        self.log.append(f"stop {self.name}")
        if self.fail_stop:
            raise RuntimeError("stuck")


WORKERS = ("storage_worker", "latency_collector", "device_discovery", "connection_collector", "packet_collector")


@pytest.fixture
def recorded(monkeypatch):
    log = []
    for name in WORKERS:
        monkeypatch.setattr(main, name, RecordingWorker(name, log))
    monkeypatch.setattr(main, "supervisor", RecordingWorker("supervisor", log))
    monkeypatch.setattr(main.broadcaster, "set_loop", lambda loop: None)
    return log


def test_storage_starts_first_and_stops_last(recorded):
    with TestClient(main.app):
        pass
    assert recorded[0] == "start storage_worker"
    assert recorded[6] == "stop supervisor", "or it would revive workers during shutdown"
    assert recorded[-1] == "stop storage_worker"
    assert len(recorded) == 12


def test_failed_start_stops_what_already_runs(recorded, monkeypatch):
    monkeypatch.setattr(
        main, "connection_collector", RecordingWorker("connection_collector", recorded, fail_start=True)
    )
    with pytest.raises(RuntimeError, match="cannot start"):
        with TestClient(main.app):
            pass
    assert "stop latency_collector" in recorded and "stop storage_worker" in recorded
    InstanceLock().acquire().release()  # the lock was given back


def test_one_worker_that_fails_to_stop_does_not_block_the_rest(recorded, monkeypatch):
    monkeypatch.setattr(main, "packet_collector", RecordingWorker("packet_collector", recorded, fail_stop=True))
    with TestClient(main.app):
        pass
    assert recorded[-1] == "stop storage_worker"


def test_second_server_on_the_same_database_is_refused(recorded):
    with InstanceLock():
        with pytest.raises(AlreadyRunningError, match="PID"):
            with TestClient(main.app):
                pass
    assert recorded == [], "it must stop before touching anything"


def test_lock_belongs_to_one_database(tmp_path):
    first = lock_path(f"sqlite:///{tmp_path.as_posix()}/a.db")
    second = lock_path(f"sqlite:///{tmp_path.as_posix()}/b.db")
    with InstanceLock(first), InstanceLock(second):
        with pytest.raises(AlreadyRunningError):
            InstanceLock(first).acquire()
    InstanceLock(first).acquire().release()


# ─── Migrations ──────────────────────────────────────────────────────────────

@pytest.fixture
def old_database(tmp_path):
    """The schema before Phase 3, with one alert and the duplicate indexes."""
    path = str(tmp_path / "old.db")
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE alerts (id INTEGER PRIMARY KEY, message TEXT);
            INSERT INTO alerts (message) VALUES ('kept');
            CREATE TABLE system_metrics (id INTEGER PRIMARY KEY, timestamp FLOAT);
            CREATE INDEX ix_system_metrics_timestamp ON system_metrics (timestamp);
            CREATE INDEX ix_system_metrics_ts ON system_metrics (timestamp);
        """)
    conn.close()
    return path


def _schema(path):
    conn = sqlite3.connect(path)
    try:
        return {
            "version": conn.execute("PRAGMA user_version").fetchone()[0],
            "alerts": [r[1] for r in conn.execute("PRAGMA table_info(alerts)")],
            "indexes": {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")},
            "rows": conn.execute("SELECT message FROM alerts").fetchall(),
        }
    finally:
        conn.close()


def test_migration_updates_the_schema_and_keeps_rows(old_database):
    migrations.run_migrations(old_database)
    migrations.run_migrations(old_database)
    schema = _schema(old_database)
    assert schema["version"] == migrations.SCHEMA_VERSION
    assert "evidence" in schema["alerts"]
    assert schema["indexes"] == {"ix_system_metrics_timestamp"}
    assert schema["rows"] == [("kept",)]


def test_failed_migration_changes_nothing_and_stops_startup(old_database, monkeypatch):
    before = _schema(old_database)
    real = migrations._migrate

    def fails_at_the_end(cur):
        real(cur)
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(migrations, "_migrate", fails_at_the_end)
    with pytest.raises(sqlite3.OperationalError):
        migrations.run_migrations(old_database)
    assert _schema(old_database) == before

    worker = TelemetryStorageWorker()
    monkeypatch.setattr(storage_service, "run_migrations", lambda: migrations.run_migrations(old_database))
    with pytest.raises(sqlite3.OperationalError):
        worker.start()
    assert worker.telemetry_status() == "STOPPED"


def test_database_from_a_newer_version_is_left_alone(old_database, caplog):
    conn = sqlite3.connect(old_database)
    conn.execute("PRAGMA user_version = 99")
    conn.close()
    migrations.run_migrations(old_database)
    assert _schema(old_database)["version"] == 99
    assert "newer NetWatch" in caplog.text


def test_models_and_migrations_agree_on_indexes(tmp_path):
    """A fresh install must not recreate what the migration removes."""
    Base.metadata.create_all(engine)
    with engine.connect() as conn:
        names = {r[0] for r in conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert not names & set(migrations._REDUNDANT_INDEXES)
    assert {"ix_system_metrics_timestamp", "ix_iface_metrics_name_ts", "ix_latency_metrics_target_ts"} <= names
