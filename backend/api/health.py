"""Health Check Router.

Three endpoints:

* ``GET /api/health`` — minimal, unauthenticated liveness probe. It deliberately
  exposes only coarse status so an anonymous caller cannot fingerprint the
  deployment, database health, or operator configuration.
* ``GET /api/health/ready`` — as public as the probe above. Answers 200 only while
  samples are being stored and the CPU and network readings in them are current,
  else 503. Use it after a deployment or restore.
* ``GET /api/health/detailed`` — authenticated diagnostics with database
  latency, background workers, environment, and scan cooldown. Protected by the
  global auth middleware plus an explicit dependency.

``telemetry_status`` is STOPPED, WARMING_UP, LIVE or STALE, taken from when the
storage worker last stored a sample. The public probe's ``status`` only says that
the HTTP process answers, so it stays "ok" while telemetry is stale.
"""
from fastapi import APIRouter, Depends, Response, status
import time
import logging

from backend.collectors.connections import connection_collector
from backend.collectors.device_discovery import device_discovery
from backend.collectors.latency import latency_collector
from backend.collectors.network import network_collector
from backend.collectors.packets import packet_collector
from backend.collectors.system import system_collector
from backend.core.config import settings
from backend.core.security import require_auth
from backend.schemas.health import HealthResponse
from backend.services.connection_service import connection_service
from backend.services.protocol_service import protocol_service
from backend.services.storage_service import storage_worker
from backend.services.supervisor import WorkerSupervisor

router = APIRouter()
logger = logging.getLogger("netwatch.api.health")

_START_TIME = time.time()

# Started and stopped with the application, see main.py.
supervisor = WorkerSupervisor({
    # The two samplers every stored sample is built from.
    "system": system_collector,
    "network": network_collector,
    "storage": storage_worker,
    "latency": latency_collector,
    "devices": device_discovery,
    "connections": connection_collector,
    "packets": packet_collector,
})


def _probe_database() -> tuple[str, float | None]:
    """Execute SELECT 1 against the database engine; return (status, latency_ms).

    Returns:
        ("ok", latency_ms)        — DB responded within 5 s.
        ("degraded", None)        — DB raised an exception or timed out.
    """
    try:
        from backend.database.session import engine
        t0 = time.perf_counter()
        with engine.connect() as conn:
            conn.execute(__import__("sqlalchemy").text("SELECT 1"))
        latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        return "ok", latency_ms
    except Exception as exc:
        logger.warning("Health DB probe failed: %s", exc)
        return "degraded", None


def _thread_state(thread, expected: bool) -> str:
    """"stopped" when not meant to run, otherwise "running" or "failed"."""
    if not expected:
        return "stopped"
    return "running" if thread is not None and thread.is_alive() else "failed"


def _worker_states() -> dict[str, str]:
    """State of every background collector thread."""
    states = {
        "system": _thread_state(system_collector._thread, system_collector._is_running),
        "network": _thread_state(network_collector._thread, network_collector._is_running),
        "latency": _thread_state(latency_collector._thread, latency_collector._is_running),
        "devices": _thread_state(device_discovery._thread, device_discovery._is_running),
        "connections": _thread_state(
            connection_collector._thread, connection_collector._is_running
        ),
        "packets": _thread_state(packet_collector._thread, packet_collector._is_running),
    }
    # A live thread can still be stuck or failing, so also ask for recent results.
    stale = {
        "system": system_collector.is_stale(),
        "network": network_collector.is_stale(),
        "latency": latency_collector.collect().is_stale,
        "connections": connection_service.get_summary().status == "STALE",
        "packets": protocol_service.get_current().status == "STALE",
    }
    return {
        name: "stale" if state == "running" and stale.get(name) else state
        for name, state in states.items()
    }


def _required_samplers_are_current() -> bool:
    """Whether the CPU and network readings that every sample carries are being taken.

    Storage keeps saving samples when a sampler stops, with the reading missing, so
    "samples are stored" alone would call such a server ready.
    """
    return all(
        collector._is_running
        and collector._thread is not None
        and collector._thread.is_alive()
        and not collector.is_stale()
        for collector in (system_collector, network_collector)
    )


@router.get("/health", response_model=HealthResponse)
def get_health():
    """Minimal public liveness probe. No database or configuration details."""
    return HealthResponse(
        status="ok",
        version=settings.VERSION,
        telemetry_status=storage_worker.telemetry_status(),
        details={"uptime_seconds": round(time.time() - _START_TIME, 2)},
    )


@router.get("/health/ready")
def get_readiness(response: Response):
    """Whether NetWatch is doing its job, not only answering.

    LIVE means a sample was committed to the database within the last seconds, so
    this needs no query of its own and an anonymous caller cannot load the database.
    The CPU and network readings must be current too. Ping, devices, connections and
    packets do not count: an unreachable target or missing capture driver is a
    monitoring result, and shows in /api/health/detailed.
    """
    ready = storage_worker.telemetry_status() == "LIVE" and _required_samplers_are_current()
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ready" if ready else "not_ready"}


@router.get("/health/detailed", response_model=HealthResponse)
def get_detailed_health(_: bool = Depends(require_auth)):
    """Authenticated diagnostics: database, telemetry, workers, environment."""
    uptime_seconds = round(time.time() - _START_TIME, 2)
    db_status, db_latency_ms = _probe_database()
    telemetry_status = storage_worker.telemetry_status()
    workers = _worker_states()

    healthy = (
        db_status == "ok"
        and telemetry_status != "STALE"
        and not {"failed", "stale"} & set(workers.values())
    )

    return HealthResponse(
        status="ok" if healthy else "degraded",
        version=settings.VERSION,
        telemetry_status=telemetry_status,
        details={
            "app": settings.PROJECT_NAME,
            "uptime_seconds": uptime_seconds,
            "database": db_status,
            "db_latency_ms": db_latency_ms,
            "telemetry_engine": "operational" if telemetry_status == "LIVE" else telemetry_status.lower(),
            "workers": workers,
            "worker_restarts": dict(supervisor.restarts),
            "environment": settings.ENVIRONMENT,
            "scan_cooldown_seconds": settings.DEVICE_SCAN_COOLDOWN_SECONDS,
        },
    )
