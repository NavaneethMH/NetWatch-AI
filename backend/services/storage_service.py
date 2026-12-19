"""Autonomous Telemetry Persistence, Retention, and WebSocket Broadcast Worker (Phase 4 & 5)
Runs independently of frontend requests under a single FastAPI application worker.
"""
import os
import threading
import time
import uuid
import json
import logging
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from typing import Optional

from sqlalchemy import delete, select

from backend.core.config import settings
from backend.database.session import IS_SQLITE, SQLITE_BUSY_TIMEOUT_MS, SessionLocal, Base, engine
from backend.database.models import (
    SystemMetricModel,
    NetworkMetricModel,
    InterfaceMetricModel,
    LatencyMetricModel,
    ProtocolMetricModel
)
from backend.database.migrations import run_migrations
from backend.collectors.system import system_collector
from backend.collectors.network import network_collector
from backend.collectors.latency import latency_collector
from backend.collectors.packets import packet_collector
from backend.detection.threats import threat_detector
from backend.services.alert_service import alert_service
from backend.services.health_score_service import health_score_service
from backend.services.broadcaster import broadcaster

logger = logging.getLogger("netwatch.storage_worker")

# Rows removed per transaction. Keeps other writers from waiting out a long delete.
_CLEANUP_BATCH = 5000
# Cleanup shares the sampling thread, so a backlog is worked off a little per tick.
_CLEANUP_BUDGET_SECONDS = 1.0
# Live readings wait for this write. Losing one sample to a lock is better than
# freezing the dashboard, which calls data delayed after 4.5 s.
_SAMPLE_BUSY_TIMEOUT_MS = 1500
# While the database keeps failing, log the reason this often instead of every tick.
_FAILURE_LOG_SECONDS = 60.0

@contextmanager
def _impatient_connection():
    """A connection that gives up on a locked database after _SAMPLE_BUSY_TIMEOUT_MS."""
    with engine.connect() as conn:
        if not IS_SQLITE:
            yield conn
            return
        # Set on the driver's connection, because going through SQLAlchemy would open a
        # transaction that the session could then not commit.
        driver = conn.connection.driver_connection
        driver.execute(f"PRAGMA busy_timeout = {_SAMPLE_BUSY_TIMEOUT_MS:d}")
        try:
            yield conn
        finally:
            # It goes back to the pool, where others expect the usual patience.
            driver.execute(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_MS:d}")


class TelemetryStorageWorker:
    """Background engine that continuously samples and persists telemetry into SQLite.
    Single-worker model: Designed strictly to run within a single application process.
    Also broadcasts each fresh telemetry snapshot to WebSocket clients via broadcaster.
    """

    def __init__(self, interval: float = settings.SAMPLING_INTERVAL_SECONDS):
        self.interval = interval
        self._stop_event = threading.Event()
        self._thread: threading.Thread = None
        self._last_cleanup_mono: float = time.monotonic()
        self._is_running = False
        # When the loop started, and when a sample was last stored successfully.
        self._started_mono: Optional[float] = None
        self._last_tick_mono: Optional[float] = None
        self._last_failure_log_mono: Optional[float] = None

    def telemetry_status(self) -> str:
        """Whether fresh samples are really being stored.

        STOPPED     the worker was never started, or was shut down
        WARMING_UP  started, first sample not stored yet
        LIVE        a sample was stored recently
        STALE       the thread died, or no sample has been stored for a while
        """
        if not self._is_running:
            return "STOPPED"
        if self._thread is None or not self._thread.is_alive():
            return "STALE"
        # Generous enough to ride out one 10 s SQLite busy timeout.
        stale_after = max(15.0, self.interval * 5)
        reference = self._last_tick_mono or self._started_mono
        if reference is None or time.monotonic() - reference > stale_after:
            return "STALE"
        return "LIVE" if self._last_tick_mono is not None else "WARMING_UP"

    def start(self):
        """Initializes database schema, executes migrations, runs startup retention cleanup, and starts background thread."""
        if self._is_running:
            logger.warning("TelemetryStorageWorker start called but worker is already active.")
            return

        Base.metadata.create_all(bind=engine)
        # Apply restrictive permissions (0600) on POSIX SQLite deployments.
        if os.name != "nt" and settings.DATABASE_URL.startswith("sqlite"):
            db_path = settings.DATABASE_URL.replace("sqlite:///", "").replace("sqlite://", "")
            if os.path.exists(db_path):
                try:
                    os.chmod(db_path, 0o600)
                except OSError:
                    pass
        # A failure stops startup: queries against a half-known schema would fail later,
        # one page at a time.
        run_migrations()

        self._stop_event.clear()
        # Run retention cleanup on startup so short runs / restarts enforce retention
        self._cleanup_if_due(force=True)

        self._last_tick_mono = None
        self._started_mono = time.monotonic()
        self._is_running = True
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="TelemetryStorageWorker")
        self._thread.start()
        logger.info("TelemetryStorageWorker started successfully.")

    def stop(self, timeout: float = 12.0):
        """Stops the storage thread. The default outlasts one 10 s SQLite busy timeout."""
        self._stop_event.set()
        self._is_running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)
            if self._thread.is_alive():
                logger.warning("TelemetryStorageWorker is still busy after %g s; leaving it behind.", timeout)
                return
        logger.info("TelemetryStorageWorker stopped cleanly.")

    def _run_loop(self):
        while not self._stop_event.is_set():
            start_time = time.monotonic()
            try:
                self._persist_and_broadcast_tick()
                self._last_tick_mono = time.monotonic()
                self._last_failure_log_mono = None
            except Exception as e:
                now = time.monotonic()
                if self._last_failure_log_mono is None or now - self._last_failure_log_mono >= _FAILURE_LOG_SECONDS:
                    self._last_failure_log_mono = now
                    logger.error(f"[TelemetryStorageWorker] Error in tick: {e}", exc_info=True)

            self._cleanup_if_due()

            elapsed = time.monotonic() - start_time
            sleep_time = max(0.1, self.interval - elapsed)
            self._stop_event.wait(timeout=sleep_time)

    def _persist_and_broadcast_tick(self):
        """Samples system and network collectors, persists to SQLite, and broadcasts via WebSockets.

        Live readings are sent even when they cannot be stored, marked with
        ``storage_ok: false``. The storage error is raised afterwards.
        """
        now_ts = time.time()
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        sample_id = str(uuid.uuid4())

        # Collect current snapshots from existing collectors
        sys_snap = system_collector.collect()
        net_snap = network_collector.collect()
        lat_snap = latency_collector.collect()

        storage_error: Optional[Exception] = None
        try:
            self._store_sample(sample_id, now_ts, now_iso, sys_snap, net_snap)
        except Exception as e:
            storage_error = e

        self._evaluate_and_broadcast(
            sample_id, now_ts, now_iso, sys_snap, net_snap, lat_snap, storage_ok=storage_error is None
        )
        if storage_error is not None:
            raise storage_error

    def _store_sample(self, sample_id, now_ts, now_iso, sys_snap, net_snap):
        """Writes one host, network and interface sample in a single transaction."""
        with _impatient_connection() as conn:
            self._write_sample(conn, sample_id, now_ts, now_iso, sys_snap, net_snap)

    def _write_sample(self, conn, sample_id, now_ts, now_iso, sys_snap, net_snap):
        db = SessionLocal(bind=conn)
        try:
            # System Metrics
            sys_row = SystemMetricModel(
                sample_id=sample_id,
                timestamp=now_ts,
                timestamp_utc=now_iso,
                cpu_percent=sys_snap.cpu.usage_percent if sys_snap.cpu.is_ready else None,
                memory_percent=sys_snap.memory.usage_percent,
                memory_used_bytes=sys_snap.memory.used_bytes,
                memory_total_bytes=sys_snap.memory.total_bytes,
                memory_available_bytes=sys_snap.memory.available_bytes,
                disk_percent=sys_snap.disk.usage_percent,
                disk_used_bytes=sys_snap.disk.used_bytes,
                disk_total_bytes=sys_snap.disk.total_bytes,
                disk_free_bytes=sys_snap.disk.free_bytes,
                disk_mount_point=sys_snap.disk.mount_point,
                uptime_seconds=sys_snap.system_uptime_seconds,
                collector_status=sys_snap.collector_status,
                unavailable_fields=json.dumps(sys_snap.unavailable_fields) if sys_snap.unavailable_fields else None
            )
            db.add(sys_row)

            # Network Metrics
            net_row = NetworkMetricModel(
                sample_id=sample_id,
                timestamp=now_ts,
                timestamp_utc=now_iso,
                status=net_snap.status,
                download_mbps=net_snap.download_mbps,
                upload_mbps=net_snap.upload_mbps,
                bytes_recv=net_snap.bytes_recv_total,
                bytes_sent=net_snap.bytes_sent_total,
                packets_recv=net_snap.packets_recv_total,
                packets_sent=net_snap.packets_sent_total,
                elapsed_seconds=net_snap.sample_interval_seconds
            )
            db.add(net_row)

            # Interface Metrics (persist relevant active or traffic-carrying adapters)
            for iface in net_snap.interfaces:
                has_traffic = (iface.bytes_recv > 0 or iface.bytes_sent > 0 or iface.is_up)
                if has_traffic:
                    iface_row = InterfaceMetricModel(
                        sample_id=sample_id,
                        timestamp=now_ts,
                        timestamp_utc=now_iso,
                        interface_name=iface.name,
                        is_up=iface.is_up,
                        download_mbps=iface.download_mbps,
                        upload_mbps=iface.upload_mbps,
                        bytes_recv=iface.bytes_recv,
                        bytes_sent=iface.bytes_sent,
                        packets_recv=iface.packets_recv,
                        packets_sent=iface.packets_sent
                    )
                    db.add(iface_row)

            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _evaluate_and_broadcast(self, sample_id, now_ts, now_iso, sys_snap, net_snap, lat_snap, storage_ok: bool):
        # 2. Evaluate deterministic alerts and compute network health score.
        # Alerts live in the database, so while it fails they cannot be judged. Trying
        # would only add another busy timeout to every step below.
        if storage_ok:
            self._evaluate_threats(net_snap)
            alert_summary = alert_service.evaluate_tick(sys_snap, net_snap, lat_snap)
        else:
            alert_summary = alert_service.last_summary
        health_score = health_score_service.calculate_score(sys_snap, net_snap, lat_snap, alert_summary)

        # 3. Fetch lightweight device summary (cheap counter query, not a full table scan)
        device_summary = None
        if storage_ok:
            try:
                from backend.services.device_service import device_service as _dev_svc
                device_summary = _dev_svc.get_device_summary().model_dump()
            except Exception as e:
                logger.warning("Device summary unavailable: %s", e)

        # 4. Fetch lightweight connection summary (Phase 10)
        try:
            from backend.services.connection_service import connection_service as _conn_svc
            conn_summary = _conn_svc.get_summary().model_dump()
        except Exception as e:
            logger.warning("Connection summary unavailable: %s", e)
            conn_summary = None

        # 5. Fetch lightweight protocol analytics summary (Phase 11)
        try:
            from backend.services.protocol_service import protocol_service as _proto_svc
            proto_summary = _proto_svc.get_summary().model_dump()
        except Exception as e:
            logger.warning("Protocol summary unavailable: %s", e)
            proto_summary = None

        # 6. Broadcast unified snapshot to all WebSocket clients
        ws_payload = {
            "type": "telemetry",
            "sample_id": sample_id,
            "timestamp_utc": now_iso,
            "system": sys_snap.model_dump(),
            "network": net_snap.model_dump(),
            "latency": lat_snap.model_dump(),
            "health_score": health_score.model_dump(),
            "alerts_summary": alert_summary.model_dump(),
            "devices": device_summary,
            "connections": conn_summary,
            "protocols": proto_summary,
            "storage_ok": storage_ok,
            # A locked database holds the sample up before it is sent.
            "age_seconds": round(max(0.0, time.time() - now_ts), 1),
        }
        broadcaster.broadcast_sync(ws_payload)

    def _evaluate_threats(self, net_snap):
        """Runs the threat rules on telemetry the other collectors already hold.

        A failure here must not stop host metrics or the live stream.
        """
        try:
            from backend.services.connection_service import connection_service
            from backend.services.protocol_service import protocol_service

            connections, scan_ts = connection_service.get_snapshot()
            report = threat_detector.observe(
                net_snap=net_snap,
                protocol_window=protocol_service.get_current(),
                connections=connections,
                connections_scan_ts=scan_ts,
            )
            if report is not None:
                alert_service.apply_threat_report(report)
        except Exception as e:
            logger.error(f"[TelemetryStorageWorker] Threat evaluation failed: {e}", exc_info=True)

    def _cleanup_if_due(self, force: bool = False):
        """Removes expired rows, spreading a large backlog over several ticks."""
        if not force and time.monotonic() - self._last_cleanup_mono < settings.CLEANUP_INTERVAL_SECONDS:
            return
        finished = True
        try:
            finished = self._run_retention_cleanup(budget_seconds=_CLEANUP_BUDGET_SECONDS)
        except Exception as e:
            logger.error(f"[TelemetryStorageWorker] Retention cleanup failed: {e}", exc_info=True)
        # An unfinished run stays due, so the next tick carries on with it.
        self._last_cleanup_mono = time.monotonic() if finished else float("-inf")

    def _run_retention_cleanup(self, budget_seconds: float = float("inf")) -> bool:
        """Purges telemetry older than TELEMETRY_RETENTION_DAYS for all time-series tables.
        Keeps alerts and devices separate (lifecycle/stateful entities).
        Returns False when the time budget ran out before everything was removed.
        """
        deadline = time.monotonic() + budget_seconds
        cutoff_ts = (datetime.now(timezone.utc) - timedelta(days=settings.TELEMETRY_RETENTION_DAYS)).timestamp()
        removed = 0
        for model in (
            SystemMetricModel, NetworkMetricModel, InterfaceMetricModel, LatencyMetricModel, ProtocolMetricModel,
        ):
            while True:
                if self._stop_event.is_set() or time.monotonic() > deadline:
                    logger.info("[TelemetryStorageWorker] Retention cleanup removed %d rows so far.", removed)
                    return False
                with SessionLocal() as db:
                    oldest = select(model.id).where(model.timestamp < cutoff_ts).limit(_CLEANUP_BATCH)
                    deleted = db.execute(
                        delete(model).where(model.id.in_(oldest)).execution_options(synchronize_session=False)
                    ).rowcount
                    db.commit()
                removed += deleted
                if deleted < _CLEANUP_BATCH:
                    break
        logger.info("[TelemetryStorageWorker] Retention cleanup removed %d rows (cutoff_ts=%s).", removed, cutoff_ts)
        return True

# The threat rules need connection attempts from the headers already captured.
packet_collector.register_tcp_callback(threat_detector.tcp_activity.record)

# Global storage worker instance
storage_worker = TelemetryStorageWorker()
