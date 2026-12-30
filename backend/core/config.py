"""NetWatch AI Core Configuration"""
import ipaddress
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# Load a project-root .env file when present. Real process environment variables
# always win (override=False), so deployments can still inject secrets directly.
try:
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / ".env", override=False)
except ImportError:  # python-dotenv is optional at runtime
    pass

def _env_bool(name: str, default: bool) -> bool:
    """Parse a permissive boolean environment variable."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


# Default ports, kept clear of the 8000 and 5173 that other local projects use.
DEFAULT_BACKEND_PORT = 8470
DEV_FRONTEND_PORT = 5470


def backend_port() -> int:
    """The port the backend listens on: NETWATCH_PORT, else the default."""
    raw = os.getenv("NETWATCH_PORT", "").strip()
    return int(raw) if raw else DEFAULT_BACKEND_PORT


def default_cors_origins() -> list:
    """Browser origins allowed when NETWATCH_CORS_ORIGINS is not set.

    The Vite dev server, plus the backend itself on its effective port, because
    the backend serves the built dashboard in production.
    """
    return [
        f"http://localhost:{DEV_FRONTEND_PORT}",
        f"http://127.0.0.1:{DEV_FRONTEND_PORT}",
        f"http://localhost:{backend_port()}",
        f"http://127.0.0.1:{backend_port()}",
    ]


# The production database when NETWATCH_DATABASE_URL does not name another one.
PRODUCTION_DEFAULT_DATABASE_URL = f"sqlite:///{BASE_DIR}/database/netwatch.db"


def _same_database(first: str, second: str) -> bool:
    """True when two database URLs lead to the same database."""
    from sqlalchemy.engine import make_url

    try:
        a, b = make_url(first), make_url(second)
    except Exception:
        return first.strip() == second.strip()
    if a.get_backend_name() == "sqlite" and b.get_backend_name() == "sqlite":
        if not a.database or not b.database or ":memory:" in (a.database, b.database):
            return False
        return os.path.normcase(os.path.realpath(a.database)) == os.path.normcase(
            os.path.realpath(b.database)
        )
    return a.render_as_string(hide_password=False) == b.render_as_string(hide_password=False)


def describe_database(url: str) -> str:
    """The file path of a SQLite URL, or the URL with any password hidden."""
    from sqlalchemy.engine import make_url

    try:
        parsed = make_url(url)
    except Exception:
        return "an unreadable database URL"
    if parsed.get_backend_name() == "sqlite":
        return parsed.database or ":memory:"
    return parsed.render_as_string(hide_password=True)


def _database_url(environment: str) -> tuple[str, str]:
    """Return the database for this kind of run, and the kind: test, production or development.

    * Tests, test scripts and previews set NETWATCH_REQUIRE_DATABASE_URL, and anything
      running under pytest counts too. They must name their database in
      NETWATCH_DATABASE_URL, so they never land on the operator's.
    * Production uses NETWATCH_DATABASE_URL, or the default file beside the code.
    * Development must name its own database in NETWATCH_DEV_DATABASE_URL. It never
      uses NETWATCH_DATABASE_URL, because backend/.env holds the production value, and
      it refuses a path that is the production database.
    """
    configured = os.getenv("NETWATCH_DATABASE_URL", "").strip()
    if _env_bool("NETWATCH_REQUIRE_DATABASE_URL", False) or "pytest" in sys.modules:
        if not configured:
            raise RuntimeError(
                "NETWATCH_DATABASE_URL is not set. Tests and previews must name their own "
                "database, so they never write to the real one."
            )
        return configured, "test"

    if environment == "production":
        return configured or PRODUCTION_DEFAULT_DATABASE_URL, "production"

    development = os.getenv("NETWATCH_DEV_DATABASE_URL", "").strip()
    if not development:
        raise RuntimeError(
            "NETWATCH_DEV_DATABASE_URL is not set. Development needs its own database: "
            "start it with run_backend.bat, which names one outside the project folder, "
            "or set NETWATCH_DEV_DATABASE_URL yourself. Real monitoring uses "
            "run_production.bat."
        )
    for production in (configured, PRODUCTION_DEFAULT_DATABASE_URL):
        if production and _same_database(development, production):
            raise RuntimeError(
                "NETWATCH_DEV_DATABASE_URL leads to the production database. Development "
                "must use a database of its own."
            )
    return development, "development"


_NUMERIC_DETECTION_SETTINGS = (
    "ALERT_PACKET_LOSS_WARNING", "ALERT_PACKET_LOSS_CRITICAL", "ALERT_PACKET_LOSS_CLEAR",
    "ALERT_LOSS_WINDOW_PROBES", "ALERT_LOSS_MIN_BAD_PROBES", "ALERT_LOSS_CRITICAL_BAD_PROBES",
    "ALERT_UNREACHABLE_PROBES",
    "THREAT_SCAN_PORTS", "THREAT_SWEEP_HOSTS", "THREAT_NEW_CONNECTIONS", "THREAT_FAILED_CONNECTIONS",
    "THREAT_UPLOAD_MBPS", "THREAT_DOWNLOAD_MBPS", "THREAT_ICMP_PER_SECOND", "THREAT_DNS_PER_SECOND",
    "THREAT_SYN_PER_SECOND", "THREAT_BASELINE_FACTOR", "THREAT_MAX_PLAUSIBLE_MBPS",
    "THREAT_CLEAR_SECONDS", "THREAT_ESCALATE_SECONDS",
)


def _env_number(name: str, default):
    """Read a positive number of the default's type. Blank keeps the default."""
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    value = type(default)(raw)
    if not value > 0:
        raise ValueError(f"{name} must be greater than 0, not {raw}")
    return value


def _is_everyone(network: str) -> bool:
    """True for a range covering every address, however it is written."""
    try:
        return ipaddress.ip_network(network, strict=False).prefixlen == 0
    except ValueError:
        return False


class Settings:
    PROJECT_NAME: str = "NetWatch AI"
    VERSION: str = "1.0.0"
    API_V1_STR: str = "/api"
    # Database URL. Defaults to the embedded SQLite database. Any SQLAlchemy URL
    # is accepted, but the analytics/retention paths currently require SQLite.
    DATABASE_URL: str = PRODUCTION_DEFAULT_DATABASE_URL
    SQLITE_URL: str = DATABASE_URL  # backward-compatible alias
    # "production", "development" or "test": which rule chose DATABASE_URL.
    DATABASE_ROLE: str = "production"
    
    # Telemetry sampling & persistence configuration
    SAMPLING_INTERVAL_SECONDS: float = 2.0  # Background tick rate
    TELEMETRY_RETENTION_DAYS: int = 7       # Configurable retention threshold
    CLEANUP_INTERVAL_SECONDS: float = 3600.0 # Retention pruning interval (1 hour)

    # Latency/Ping configuration (Phase 7)
    PING_TARGET: str = os.getenv("PING_TARGET", "1.1.1.1")
    PING_INTERVAL_SECONDS: int = int(os.getenv("PING_INTERVAL_SECONDS", "5"))
    PING_COUNT: int = int(os.getenv("PING_COUNT", "4"))

    # Alert Thresholds & Consecutive-Sample Configuration (Phase 8)
    ALERT_CPU_WARNING: float = float(os.getenv("ALERT_CPU_WARNING", "80.0"))
    ALERT_CPU_CRITICAL: float = float(os.getenv("ALERT_CPU_CRITICAL", "95.0"))

    ALERT_MEMORY_WARNING: float = float(os.getenv("ALERT_MEMORY_WARNING", "80.0"))
    ALERT_MEMORY_CRITICAL: float = float(os.getenv("ALERT_MEMORY_CRITICAL", "95.0"))

    ALERT_DISK_WARNING: float = float(os.getenv("ALERT_DISK_WARNING", "85.0"))
    ALERT_DISK_CRITICAL: float = float(os.getenv("ALERT_DISK_CRITICAL", "95.0"))

    ALERT_LATENCY_WARNING_MS: float = float(os.getenv("ALERT_LATENCY_WARNING_MS", "100.0"))
    ALERT_LATENCY_CRITICAL_MS: float = float(os.getenv("ALERT_LATENCY_CRITICAL_MS", "250.0"))

    # Packet-loss alerts are judged over a window of probes. The health score still
    # compares each single probe with the first two limits.
    ALERT_PACKET_LOSS_WARNING: float = 10.0
    ALERT_PACKET_LOSS_CRITICAL: float = 25.0
    ALERT_PACKET_LOSS_CLEAR: float = 5.0
    ALERT_LOSS_WINDOW_PROBES: int = 12
    ALERT_LOSS_MIN_BAD_PROBES: int = 3
    ALERT_LOSS_CRITICAL_BAD_PROBES: int = 4
    # Failed probes in a row before the target counts as unreachable, and good
    # ones in a row before it counts as back.
    ALERT_UNREACHABLE_PROBES: int = 2

    # Threat indicators. Each one is described in .env.example.
    THREAT_DETECTION_ENABLED: bool = True
    THREAT_SCAN_PORTS: int = 15
    THREAT_SWEEP_HOSTS: int = 25
    THREAT_NEW_CONNECTIONS: int = 100
    THREAT_FAILED_CONNECTIONS: int = 20
    THREAT_UPLOAD_MBPS: float = 20.0
    THREAT_DOWNLOAD_MBPS: float = 100.0
    THREAT_ICMP_PER_SECOND: float = 50.0
    THREAT_DNS_PER_SECOND: float = 200.0
    THREAT_SYN_PER_SECOND: float = 200.0
    THREAT_BASELINE_FACTOR: float = 5.0
    THREAT_MAX_PLAUSIBLE_MBPS: float = 10_000.0
    THREAT_CLEAR_SECONDS: float = 120.0
    THREAT_ESCALATE_SECONDS: float = 300.0
    THREAT_WEB_PORTS: frozenset = frozenset({80, 443})
    THREAT_IGNORE_HOSTS: frozenset = frozenset()

    # Consecutive sample protection
    ALERT_CONSECUTIVE_SAMPLES: int = int(os.getenv("ALERT_CONSECUTIVE_SAMPLES", "3"))
    ALERT_RESOLVE_CONSECUTIVE_SAMPLES: int = int(os.getenv("ALERT_RESOLVE_CONSECUTIVE_SAMPLES", "2"))

    # Device discovery configuration (Phase 9)
    DEVICE_DISCOVERY_INTERVAL_SECONDS: int = int(os.getenv("DEVICE_DISCOVERY_INTERVAL_SECONDS", "60"))
    DEVICE_OFFLINE_AFTER_MISSED_SCANS: int = int(os.getenv("DEVICE_OFFLINE_AFTER_MISSED_SCANS", "3"))
    # Max subnet host count allowed for automatic discovery. Subnets with more hosts require explicit config.
    DEVICE_MAX_AUTO_SCAN_HOSTS: int = int(os.getenv("DEVICE_MAX_AUTO_SCAN_HOSTS", "512"))
    # Timeout in ms per ICMP ping during sweep
    DEVICE_PING_SWEEP_TIMEOUT_MS: int = int(os.getenv("DEVICE_PING_SWEEP_TIMEOUT_MS", "500"))
    # Max concurrent ping workers in the sweep thread pool
    DEVICE_PING_SWEEP_WORKERS: int = int(os.getenv("DEVICE_PING_SWEEP_WORKERS", "32"))
    # Minimum seconds between operator-triggered manual scans (rate-limit cooldown)
    DEVICE_SCAN_COOLDOWN_SECONDS: int = int(os.getenv("DEVICE_SCAN_COOLDOWN_SECONDS", "60"))

    # Active Connections configuration (Phase 10)
    CONNECTION_SCAN_INTERVAL_SECONDS: float = float(os.getenv("CONNECTION_SCAN_INTERVAL_SECONDS", "5.0"))

    # Security & Hardening configuration (Phase 13.1)
    ENVIRONMENT: str = "development"
    API_KEY: str = ""
    API_KEY_PREVIOUS: list = []
    # Optional TOTP secret (base32). When set, browser logins must also supply a
    # valid one-time code. Header-key automation remains unaffected.
    TOTP_SECRET: str = ""
    # Failed-login lockout.
    LOGIN_MAX_ATTEMPTS: int = 5
    LOGIN_LOCKOUT_SECONDS: int = 900
    LOGIN_GLOBAL_MAX_ATTEMPTS: int = 0  # 0 disables the global lockout
    # Optional shared state backend for rate limiting, WS tickets, session
    # revocation, and lockout across multiple processes/instances.
    REDIS_URL: str = ""
    # API docs (/docs, /redoc, /openapi.json). Off by default in production.
    ENABLE_DOCS: bool = True
    # Whether GET /api/health is reachable without authentication.
    PUBLIC_HEALTH: bool = True
    # Whether the API also serves the built dashboard from frontend/dist.
    SERVE_DASHBOARD: bool = False
    # Optional TLS termination for the built-in Uvicorn launcher.
    SSL_CERTFILE: str = ""
    SSL_KEYFILE: str = ""
    CORS_ORIGINS: list = [
        f"http://localhost:{DEV_FRONTEND_PORT}",
        f"http://127.0.0.1:{DEV_FRONTEND_PORT}",
        f"http://localhost:{DEFAULT_BACKEND_PORT}",
        f"http://127.0.0.1:{DEFAULT_BACKEND_PORT}",
    ]
    WS_MAX_CLIENTS: int = 20
    # Proxies whose X-Forwarded-For entries are believed (addresses or networks).
    TRUSTED_PROXIES: list = ["127.0.0.1"]

    def __init__(self):
        self.PING_TARGET = os.getenv("PING_TARGET", "1.1.1.1")
        self.PING_INTERVAL_SECONDS = int(os.getenv("PING_INTERVAL_SECONDS", "5"))
        self.PING_COUNT = int(os.getenv("PING_COUNT", "4"))

        self.ALERT_CPU_WARNING = float(os.getenv("ALERT_CPU_WARNING", "80.0"))
        self.ALERT_CPU_CRITICAL = float(os.getenv("ALERT_CPU_CRITICAL", "95.0"))
        self.ALERT_MEMORY_WARNING = float(os.getenv("ALERT_MEMORY_WARNING", "80.0"))
        self.ALERT_MEMORY_CRITICAL = float(os.getenv("ALERT_MEMORY_CRITICAL", "95.0"))
        self.ALERT_DISK_WARNING = float(os.getenv("ALERT_DISK_WARNING", "85.0"))
        self.ALERT_DISK_CRITICAL = float(os.getenv("ALERT_DISK_CRITICAL", "95.0"))
        self.ALERT_LATENCY_WARNING_MS = float(os.getenv("ALERT_LATENCY_WARNING_MS", "100.0"))
        self.ALERT_LATENCY_CRITICAL_MS = float(os.getenv("ALERT_LATENCY_CRITICAL_MS", "250.0"))
        # Each default above can be overridden by an environment variable of the same name.
        for name in _NUMERIC_DETECTION_SETTINGS:
            setattr(self, name, _env_number(name, getattr(type(self), name)))
        # Rules run every 5 s, so a shorter quiet period would close and reopen alerts.
        self.THREAT_CLEAR_SECONDS = max(30.0, self.THREAT_CLEAR_SECONDS)
        self.THREAT_DETECTION_ENABLED = _env_bool("THREAT_DETECTION_ENABLED", True)
        ports = os.getenv("THREAT_WEB_PORTS", "").strip() or "80,443"
        self.THREAT_WEB_PORTS = frozenset(int(p) for p in ports.split(",") if p.strip())
        self.THREAT_IGNORE_HOSTS = frozenset(
            h.strip() for h in os.getenv("THREAT_IGNORE_HOSTS", "").split(",") if h.strip()
        )

        self.ALERT_CONSECUTIVE_SAMPLES = int(os.getenv("ALERT_CONSECUTIVE_SAMPLES", "3"))
        self.ALERT_RESOLVE_CONSECUTIVE_SAMPLES = int(os.getenv("ALERT_RESOLVE_CONSECUTIVE_SAMPLES", "2"))

        self.DEVICE_DISCOVERY_INTERVAL_SECONDS = int(os.getenv("DEVICE_DISCOVERY_INTERVAL_SECONDS", "60"))
        self.DEVICE_OFFLINE_AFTER_MISSED_SCANS = int(os.getenv("DEVICE_OFFLINE_AFTER_MISSED_SCANS", "3"))
        self.DEVICE_MAX_AUTO_SCAN_HOSTS = int(os.getenv("DEVICE_MAX_AUTO_SCAN_HOSTS", "512"))
        self.DEVICE_PING_SWEEP_TIMEOUT_MS = int(os.getenv("DEVICE_PING_SWEEP_TIMEOUT_MS", "500"))
        self.DEVICE_PING_SWEEP_WORKERS = int(os.getenv("DEVICE_PING_SWEEP_WORKERS", "32"))
        self.DEVICE_SCAN_COOLDOWN_SECONDS = int(os.getenv("DEVICE_SCAN_COOLDOWN_SECONDS", "60"))

        self.CONNECTION_SCAN_INTERVAL_SECONDS = float(os.getenv("CONNECTION_SCAN_INTERVAL_SECONDS", "5.0"))

        self.ENVIRONMENT = os.getenv("NETWATCH_ENV", "development").lower()
        self.API_KEY = os.getenv("NETWATCH_API_KEY", "")
        self.API_KEY_PREVIOUS = [
            key.strip()
            for key in os.getenv("NETWATCH_API_KEY_PREVIOUS", "").split(",")
            if key.strip()
        ]
        self.TOTP_SECRET = os.getenv("NETWATCH_TOTP_SECRET", "").strip()
        self.LOGIN_MAX_ATTEMPTS = int(os.getenv("NETWATCH_LOGIN_MAX_ATTEMPTS", "5"))
        self.LOGIN_LOCKOUT_SECONDS = int(os.getenv("NETWATCH_LOGIN_LOCKOUT_SECONDS", "900"))
        self.LOGIN_GLOBAL_MAX_ATTEMPTS = int(os.getenv("NETWATCH_LOGIN_GLOBAL_MAX_ATTEMPTS", "0"))
        self.REDIS_URL = os.getenv("NETWATCH_REDIS_URL", "").strip()
        self.SSL_CERTFILE = os.getenv("NETWATCH_SSL_CERTFILE", "").strip()
        self.SSL_KEYFILE = os.getenv("NETWATCH_SSL_KEYFILE", "").strip()

        # API documentation defaults to on in development and off in production.
        self.ENABLE_DOCS = _env_bool(
            "NETWATCH_ENABLE_DOCS", self.ENVIRONMENT != "production"
        )
        self.PUBLIC_HEALTH = _env_bool("NETWATCH_PUBLIC_HEALTH", True)
        # Development uses the Vite server, which rebuilds on every change.
        self.SERVE_DASHBOARD = _env_bool(
            "NETWATCH_SERVE_DASHBOARD", self.ENVIRONMENT == "production"
        )
        self.TELEMETRY_RETENTION_DAYS = _env_number("TELEMETRY_RETENTION_DAYS", 7)

        self.DATABASE_URL, self.DATABASE_ROLE = _database_url(self.ENVIRONMENT)
        self.SQLITE_URL = self.DATABASE_URL

        cors_raw = os.getenv("NETWATCH_CORS_ORIGINS") or os.getenv("CORS_ORIGINS", "")
        if cors_raw.strip():
            self.CORS_ORIGINS = [orig.strip() for orig in cors_raw.split(",") if orig.strip()]
        else:
            self.CORS_ORIGINS = default_cors_origins()

        self.WS_MAX_CLIENTS = int(os.getenv("WS_MAX_CLIENTS", "20"))

        # "*" and "/0" are dropped: trusting everyone means believing whatever address
        # a client claims, which defeats the sign-in lockout and rate limit.
        proxies_raw = os.getenv("NETWATCH_TRUSTED_PROXIES") or os.getenv("FORWARDED_ALLOW_IPS", "")
        proxies = [proxy.strip() for proxy in proxies_raw.split(",")]
        self.TRUSTED_PROXIES = [
            p for p in proxies if p and p != "*" and not _is_everyone(p)
        ] or ["127.0.0.1"]

settings = Settings()
