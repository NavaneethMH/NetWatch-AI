# -*- coding: utf-8 -*-
"""Regression tests for figures the dashboard displays.

Covers data coverage for tables without a ``timestamp`` column, honest telemetry
status in the health endpoints, and the isolation of standalone test scripts.
"""
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api import health as health_module
from backend.core.config import settings
from backend.database.models import AlertModel, DeviceModel
from backend.database.session import SessionLocal
from backend.main import app
from backend.services.analytics_service import analytics_service
from backend.services.storage_service import TelemetryStorageWorker

client = TestClient(app)
AUTH_HEADERS = {"X-NetWatch-Key": settings.API_KEY}
REPO_ROOT = Path(__file__).resolve().parents[2]


# ─── Coverage ────────────────────────────────────────────────────────────────

@pytest.fixture
def alert_and_device():
    """One alert and one device with known times, removed afterwards."""
    db = SessionLocal()
    alert = AlertModel(
        alert_id="coverage-alert", type="CPU_HIGH", severity="WARNING", status="RESOLVED",
        source="coverage-test", message="m", metric_name="cpu_percent",
        opened_at=1_000.0, opened_at_utc="x", last_seen_at=1_500.0, last_seen_at_utc="x",
    )
    device = DeviceModel(
        mac_address="02:00:00:00:00:01", ip_address="192.0.2.1", interface_name="test0",
        first_seen=2_000.0, first_seen_utc="x", last_seen=2_600.0, last_seen_utc="x",
    )
    db.add_all([alert, device])
    db.commit()
    yield
    db.delete(alert)
    db.delete(device)
    db.commit()
    db.close()


def _coverage(table: str):
    return next(t for t in analytics_service.get_coverage().tables if t.table == table)


def test_coverage_counts_alerts_and_devices(alert_and_device):
    db = SessionLocal()
    try:
        alerts, devices = db.query(AlertModel).count(), db.query(DeviceModel).count()
    finally:
        db.close()

    assert alerts >= 1 and devices >= 1
    assert _coverage("alerts").row_count == alerts
    assert _coverage("devices").row_count == devices


def test_coverage_uses_each_tables_own_time_columns(alert_and_device):
    assert _coverage("alerts").oldest_ts == 1_000.0
    devices = _coverage("devices")
    assert devices.oldest_ts == 2_000.0
    assert devices.newest_ts >= 2_600.0


def test_coverage_does_not_claim_a_retention_nothing_enforces():
    """The cleanup job never deletes alerts or devices."""
    for table in ("alerts", "devices"):
        assert _coverage(table).retention_seconds is None
        assert _coverage(table).retention_human == "unlimited"


# ─── Telemetry status ────────────────────────────────────────────────────────

def _alive_thread(stop: threading.Event) -> threading.Thread:
    thread = threading.Thread(target=stop.wait, daemon=True)
    thread.start()
    return thread


def _dead_thread() -> threading.Thread:
    thread = threading.Thread(target=lambda: None)
    thread.start()
    thread.join()
    return thread


@pytest.fixture
def running_worker():
    """A worker that looks started, without sampling the host."""
    stop = threading.Event()
    worker = TelemetryStorageWorker(interval=2.0)
    worker._is_running = True
    worker._thread = _alive_thread(stop)
    worker._started_mono = time.monotonic()
    yield worker
    stop.set()


def test_worker_status_is_stopped_before_start():
    assert TelemetryStorageWorker().telemetry_status() == "STOPPED"


def test_worker_status_follows_completed_ticks(running_worker):
    assert running_worker.telemetry_status() == "WARMING_UP"
    running_worker._last_tick_mono = time.monotonic()
    assert running_worker.telemetry_status() == "LIVE"
    running_worker._last_tick_mono = time.monotonic() - 3600
    assert running_worker.telemetry_status() == "STALE"


def test_worker_that_never_completes_a_tick_becomes_stale(running_worker):
    running_worker._started_mono = time.monotonic() - 3600
    assert running_worker.telemetry_status() == "STALE"


def test_worker_status_is_stale_when_its_thread_died(running_worker):
    running_worker._last_tick_mono = time.monotonic()
    running_worker._thread = _dead_thread()
    assert running_worker.telemetry_status() == "STALE"


def test_failed_tick_does_not_count_as_live(running_worker, monkeypatch):
    def broken_tick():
        running_worker._stop_event.set()
        raise RuntimeError("database is locked")

    monkeypatch.setattr(running_worker, "_persist_and_broadcast_tick", broken_tick)
    running_worker._run_loop()
    assert running_worker._last_tick_mono is None


def test_completed_tick_counts_as_live(running_worker, monkeypatch):
    monkeypatch.setattr(
        running_worker, "_persist_and_broadcast_tick", running_worker._stop_event.set
    )
    running_worker._run_loop()
    assert running_worker.telemetry_status() == "LIVE"


# ─── Health endpoints ────────────────────────────────────────────────────────

def test_public_health_does_not_claim_live_without_a_worker():
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json()["telemetry_status"] == "STOPPED"


def test_detailed_health_is_degraded_when_telemetry_is_stale(monkeypatch):
    monkeypatch.setattr(health_module.storage_worker, "telemetry_status", lambda: "STALE")
    body = client.get("/api/health/detailed", headers=AUTH_HEADERS).json()
    assert body["status"] == "degraded"
    assert body["telemetry_status"] == "STALE"
    assert body["details"]["telemetry_engine"] == "stale"
    assert body["details"]["database"] == "ok"


def test_detailed_health_reports_a_dead_collector(monkeypatch):
    collector = health_module.connection_collector
    monkeypatch.setattr(collector, "_is_running", True)
    monkeypatch.setattr(collector, "_thread", _dead_thread())
    body = client.get("/api/health/detailed", headers=AUTH_HEADERS).json()
    assert body["details"]["workers"]["connections"] == "failed"
    assert body["status"] == "degraded"


def test_public_health_does_not_list_workers():
    assert "workers" not in client.get("/api/health").json()["details"]


# ─── Standalone scripts ──────────────────────────────────────────────────────

def test_standalone_scripts_never_use_the_configured_database(tmp_path):
    """Scripts run outside pytest must not write to the operator's database."""
    configured = f"sqlite:///{(tmp_path / 'operator.db').as_posix()}"
    code = (
        "from backend.tests.isolated_db import use_temporary_database; use_temporary_database();"
        "from backend.database.session import engine; print(engine.url)"
    )
    env = {
        **os.environ,
        "NETWATCH_DATABASE_URL": configured,
        "PYTHONPATH": str(REPO_ROOT),
    }
    out = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60
    )
    assert out.returncode == 0, out.stderr
    assert "operator.db" not in out.stdout
    assert "netwatch-script-" in out.stdout
