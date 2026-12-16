"""NetWatch AI Backend Entrypoint with Lifespan Management and Worker Enforcement"""
from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from contextlib import asynccontextmanager
import asyncio
import logging
import os
import sys

from backend.core.config import settings
from backend.core.security import (
    build_auth_denied_response,
    request_is_authenticated,
    request_within_rate_limit,
)
from backend.api.auth import router as auth_router
from backend.api.health import router as health_router
from backend.api.system import router as system_router
from backend.api.network import router as network_router
from backend.api.latency import router as latency_router
from backend.api.alerts import router as alerts_router
from backend.api.health_score import router as health_score_router
from backend.api.websocket import router as websocket_router
from backend.api.devices import router as devices_router
from backend.api.connections import router as connections_router
from backend.api.protocols import router as protocols_router
from backend.api.analytics import router as analytics_router
from backend.services.storage_service import storage_worker
from backend.collectors.latency import latency_collector
from backend.collectors.device_discovery import device_discovery
from backend.collectors.connections import connection_collector
from backend.collectors.packets import packet_collector
from backend.services.device_service import device_service  # noqa: F401 – registers callback
from backend.services.connection_service import connection_service  # noqa: F401 – registers callback
from backend.services.protocol_service import protocol_service  # noqa: F401 – registers callback
from backend.services.broadcaster import broadcaster

# Configure logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("netwatch.main")

# Paths that are unconditionally public. Health and docs are gated at runtime by
# NETWATCH_PUBLIC_HEALTH and NETWATCH_ENABLE_DOCS respectively.
_PUBLIC_PATHS = {
    "/",
    "/favicon.ico",
}

_DOCS_PREFIXES = ("/docs", "/redoc", "/openapi")

# Paths that require operator (write) auth — protected by require_operator_auth at route level
_OPERATION_WRITE_PREFIXES = (
    "/api/devices/scan",
    "/api/alerts/",
)

# CSRF-protected state-changing methods
_STATE_CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _is_public_path(path: str) -> bool:
    if path in _PUBLIC_PATHS:
        return True
    if path == "/api/health" and settings.PUBLIC_HEALTH:
        return True
    if path.startswith(_DOCS_PREFIXES):
        return bool(settings.ENABLE_DOCS)
    return False


def _is_docs_path(path: str) -> bool:
    return path.startswith(_DOCS_PREFIXES)


def _is_state_changing_path(path: str) -> bool:
    return any(path.startswith(p) for p in _OPERATION_WRITE_PREFIXES)


def _is_auth_path(path: str) -> bool:
    """Auth routes are reachable without a session so login can happen."""
    return path == "/api/auth" or path.startswith("/api/auth/")

# ==============================================================================
# SINGLE-WORKER ENFORCEMENT & ARCHITECTURE SPECIFICATION
#
# NetWatch AI utilizes an in-process, stateful telemetry engine:
# 1. Monotonic elapsed-time delta counters require state continuity within the process.
# 2. Background autonomous SQLite persistence runs once every SAMPLING_INTERVAL_SECONDS.
# 3. Running multi-worker Uvicorn (e.g. `uvicorn --workers 4`) is UNSUPPORTED because:
#    - Multiple independent sampling threads will produce interleaved, overlapping database ticks.
#    - High-frequency delta resets across processes produce erratic Mbps readings.
#
# NetWatch is designed to scale horizontally by deploying separate instances per host,
# NOT by spawning multiple workers on the same machine.
# ==============================================================================
PID_FILE = os.path.join(os.path.dirname(__file__), "netwatch.pid")

def check_single_worker_environment():
    """Detects active competing workers while safely handling stale PID files from crashes."""
    current_pid = os.getpid()
    if os.path.exists(PID_FILE):
        try:
            with open(PID_FILE, "r") as f:
                content = f.read().strip()
                existing_pid = int(content) if content else None

            if existing_pid and existing_pid != current_pid:
                import psutil
                if psutil.pid_exists(existing_pid):
                    # Check if process is still running Python/Uvicorn or is an unrelated recycled PID
                    try:
                        proc = psutil.Process(existing_pid)
                        cmdline = " ".join(proc.cmdline())
                        if "uvicorn" in cmdline.lower() or "python" in cmdline.lower():
                            logger.warning(
                                f"⚠️ MULTI-WORKER DETECTED! Another active NetWatch process (PID {existing_pid}) is running. "
                                f"NetWatch strictly requires a SINGLE worker process. Multi-worker Uvicorn configurations "
                                f"cause overlapping ticks, lock contention, and counter desynchronization."
                            )
                        else:
                            # Stale PID: process exists but is an unrelated application that reused the OS PID
                            logger.info(f"Overwriting stale PID file (PID {existing_pid} is no longer NetWatch).")
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        logger.info(f"Overwriting stale PID file (PID {existing_pid} does not exist).")
                else:
                    # Dead process
                    logger.info(f"Cleaned up stale PID file from previously terminated PID {existing_pid}.")
        except Exception as e:
            logger.debug(f"PID check exception (safely continuing): {e}")

    try:
        with open(PID_FILE, "w") as f:
            f.write(str(current_pid))
    except Exception as e:
        logger.warning(f"Could not write PID file: {e}")

_MIN_KEY_LENGTH = 20


def warn_about_weak_configuration() -> None:
    """Log settings that weaken sign-in protection. Never logs the key itself."""
    key = settings.API_KEY.strip()
    if key and len(key) < _MIN_KEY_LENGTH:
        logger.warning(
            "NETWATCH_API_KEY is shorter than %d characters. Keys sent as X-NetWatch-Key are "
            "limited only by the request rate, so a short key can be guessed. Generate one with: "
            'python -c "import secrets; print(secrets.token_urlsafe(32))"',
            _MIN_KEY_LENGTH,
        )
    if not settings.ALERT_PACKET_LOSS_CLEAR < settings.ALERT_PACKET_LOSS_WARNING <= settings.ALERT_PACKET_LOSS_CRITICAL:
        logger.warning(
            "Packet-loss limits should rise from clear (%g%%) to warning (%g%%) to critical (%g%%). "
            "Values copied from an older .env.example (5 and 20) make alerts open and close repeatedly; "
            "the current defaults are 5, 10 and 25.",
            settings.ALERT_PACKET_LOSS_CLEAR, settings.ALERT_PACKET_LOSS_WARNING,
            settings.ALERT_PACKET_LOSS_CRITICAL,
        )
    if os.getenv("NETWATCH_TRUST_PROXY", "").lower() in {"1", "true", "yes"} and not os.getenv(
        "NETWATCH_TRUSTED_PROXIES"
    ):
        logger.warning(
            "NETWATCH_TRUST_PROXY no longer affects client addresses. If your proxy does not "
            "run on this machine, list its address in NETWATCH_TRUSTED_PROXIES; otherwise its "
            "users share one sign-in lockout."
        )


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Fail-closed security check: refuse to boot in production without a key.
    if not settings.API_KEY.strip():
        if settings.ENVIRONMENT == "production":
            raise RuntimeError(
                "NETWATCH_API_KEY is not configured. Refusing to start in production "
                "because all requests would be denied. Set NETWATCH_API_KEY."
            )
        logger.warning(
            "NETWATCH_API_KEY is not configured. All API requests will be denied (403). "
            "Set NETWATCH_API_KEY to enable access."
        )

    warn_about_weak_configuration()

    # Enforce single worker check with stale PID protection
    check_single_worker_environment()

    # Capture asyncio event loop for thread-safe WebSocket broadcast
    loop = asyncio.get_running_loop()
    broadcaster.set_loop(loop)

    # Startup: Start autonomous background workers
    logger.info("Starting NetWatch autonomous storage and telemetry worker...")
    storage_worker.start()
    logger.info("Starting NetWatch latency probe collector...")
    latency_collector.start()
    logger.info("Starting NetWatch LAN device discovery worker...")
    device_discovery.start()
    logger.info("Starting NetWatch host active connection collector...")
    connection_collector.start()
    logger.info("Starting NetWatch packet and protocol analytics collector...")
    packet_collector.start()

    yield

    # Shutdown: Cleanly stop all background workers then remove pid file
    logger.info("Stopping NetWatch background workers...")
    packet_collector.stop()
    connection_collector.stop()
    device_discovery.stop()
    storage_worker.stop()
    latency_collector.stop()
    if os.path.exists(PID_FILE):
        try:
            os.remove(PID_FILE)
        except Exception:
            pass

app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    description="Real-time Network Telemetry and Anomaly Monitoring System",
    lifespan=lifespan
)

# CORS setup with explicit allowed origins, methods, and headers (Phase 13.1)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Accept", "Authorization", "X-NetWatch-Key"],
)


# ─── Authentication Middleware (fail-closed, all environments) ────────────────
@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    """Enforces operator authentication on every HTTP request.

    - Public paths (/, /api/health, /docs, /openapi.json) are exempt.
    - Auth routes (/api/auth/*) are exempt so a browser can log in; those routes
      perform their own authorization and rate limiting.
    - If NETWATCH_API_KEY is not configured, ALL requests are denied 403.
    - Otherwise the caller must present either a valid HttpOnly session cookie or
      a valid X-NetWatch-Key header.
    - State-changing methods on operator endpoints also require a CSRF origin check.
    """
    path = request.url.path

    # Let CORS preflight requests through untouched.
    if request.method == "OPTIONS":
        return await call_next(request)

    # API documentation is disabled unless explicitly enabled. Hide it entirely
    # (404) rather than merely requiring auth, so a disabled deployment does not
    # advertise its schema.
    if _is_docs_path(path) and not settings.ENABLE_DOCS:
        return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={"detail": "Not Found"})

    # Skip auth for public paths
    if _is_public_path(path):
        return await call_next(request)

    # Login/logout/ticket issuance authenticate themselves.
    if _is_auth_path(path):
        return await call_next(request)

    # WebSocket upgrades cannot send custom headers from browsers; the WS endpoint
    # performs its own authentication (session cookie, ticket, or header).
    if path.startswith("/ws/"):
        return await call_next(request)

    # Rate limit every request, per session when there is one, else per client IP.
    if not request_within_rate_limit(request):
        return build_auth_denied_response(
            "Rate limit exceeded. Try again later.",
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        )

    if not settings.API_KEY.strip():
        return build_auth_denied_response(
            "Access denied: server authorization key is not configured."
        )

    if not request_is_authenticated(request):
        return build_auth_denied_response(
            "Authentication required: missing or invalid credentials.",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    # CSRF protection for state-changing requests on operator endpoints.
    # Only enforce when the browser supplies Origin/Referer. Non-browser clients
    # (curl, scripts, service integrations) authenticate with the secret header and
    # cannot be driven by a victim's browser, so they are allowed without these headers.
    if request.method in _STATE_CHANGING_METHODS and _is_state_changing_path(path):
        origin = request.headers.get("origin")
        referer = request.headers.get("referer")
        if origin or referer:
            allowed_origins = set(settings.CORS_ORIGINS)
            origin_ok = origin in allowed_origins if origin else False
            referer_ok = bool(referer) and any(
                referer == o or referer.startswith(o + "/") for o in allowed_origins
            )
            if not origin_ok and not referer_ok:
                return build_auth_denied_response(
                    "CSRF check failed: request origin not allowed.",
                    status_code=status.HTTP_403_FORBIDDEN,
                )

    return await call_next(request)


# Registered after the auth middleware so it also covers refused requests.
@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    """Stop browsers from sniffing, framing, caching, or running API responses."""
    response = await call_next(request)
    # The docs page loads its own scripts and styles, so only framing is blocked.
    policy = "frame-ancestors 'none'"
    if not _is_docs_path(request.url.path):
        policy = f"default-src 'none'; {policy}"
        response.headers.setdefault("Cache-Control", "no-store")
    response.headers.setdefault("Content-Security-Policy", policy)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


# Mount API routers
app.include_router(auth_router, prefix="/api", tags=["Authentication"])
app.include_router(health_router, prefix="/api", tags=["Health"])
app.include_router(system_router, prefix="/api", tags=["System Telemetry"])
app.include_router(network_router, prefix="/api", tags=["Network Telemetry"])
app.include_router(latency_router, prefix="/api", tags=["Latency Monitoring"])
app.include_router(alerts_router, prefix="/api", tags=["Alerts Engine"])
app.include_router(health_score_router, prefix="/api", tags=["Network Health Score"])
app.include_router(devices_router, prefix="/api", tags=["Device Discovery"])
app.include_router(connections_router, prefix="/api", tags=["Active Connections"])
app.include_router(protocols_router, prefix="/api", tags=["Protocol Analytics"])
app.include_router(analytics_router, prefix="/api", tags=["Historical Analytics"])
app.include_router(websocket_router, tags=["WebSocket Telemetry"])

if __name__ == "__main__":
    import os

    import uvicorn

    # Single worker strictly enforced: workers=1. The in-process state backend
    # (rate limits, tickets, sessions, lockouts) is not shared across workers.
    # Optional TLS termination: set NETWATCH_SSL_CERTFILE and NETWATCH_SSL_KEYFILE.
    tls_kwargs = {}
    if settings.SSL_CERTFILE and settings.SSL_KEYFILE:
        tls_kwargs = {
            "ssl_certfile": settings.SSL_CERTFILE,
            "ssl_keyfile": settings.SSL_KEYFILE,
        }
        logger.info("TLS enabled for the built-in Uvicorn launcher.")

    is_dev = settings.ENVIRONMENT != "production"
    uvicorn.run(
        "backend.main:app",
        host=os.getenv("NETWATCH_HOST", "127.0.0.1"),
        port=int(os.getenv("NETWATCH_PORT", "8000")),
        # Auto-reload is a development convenience only; never in production.
        reload=is_dev,
        workers=1,
        proxy_headers=True,
        forwarded_allow_ips=settings.TRUSTED_PROXIES,
        **tls_kwargs,
    )
