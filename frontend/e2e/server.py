"""Runs the real backend in production mode for the browser tests.

Uses a temporary database with two made-up alerts and the throwaway key from
playwright.config.ts. Never touches the operator's database or key.
"""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

folder = tempfile.mkdtemp(prefix="netwatch-e2e-")
os.environ.update({
    "NETWATCH_ENV": "production",
    "NETWATCH_API_KEY": os.environ["E2E_KEY"],
    "NETWATCH_API_KEY_PREVIOUS": "",
    "NETWATCH_TOTP_SECRET": "",
    "NETWATCH_REDIS_URL": "",
    "NETWATCH_DATABASE_URL": f"sqlite:///{Path(folder).as_posix()}/netwatch.db",
    "NETWATCH_HOST": "127.0.0.1",
    "NETWATCH_PORT": os.environ["E2E_PORT"],
    "NETWATCH_CORS_ORIGINS": f"http://127.0.0.1:{os.environ['E2E_PORT']}",
    "NETWATCH_RATE_LIMIT_MAX": "2000",
    "NETWATCH_SSL_CERTFILE": "",
    "NETWATCH_SSL_KEYFILE": "",
    "PING_TARGET": "127.0.0.1",
    "DEVICE_DISCOVERY_INTERVAL_SECONDS": "3600",
    "DEVICE_MAX_AUTO_SCAN_HOSTS": "1",  # no sweep of the network the tests run on
})

from backend import run  # noqa: E402
from backend.database.models import AlertModel  # noqa: E402
from backend.database.session import Base, SessionLocal, engine  # noqa: E402

Base.metadata.create_all(engine)
now = time.time()
stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
with SessionLocal() as db:
    for i in range(2):
        db.add(AlertModel(
            alert_id=f"e2e-{i}", type="THREAT_E2E", severity="WARNING", status="OPEN", source=f"192.0.2.{i + 1}",
            message=f"Synthetic browser-test alert {i + 1}", metric_name="synthetic",
            opened_at=now, opened_at_utc=stamp, last_seen_at=now, last_seen_at_utc=stamp, occurrence_count=1,
        ))
    db.commit()

run.main()
