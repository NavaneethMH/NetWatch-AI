"""Database connection and session engine.

SQLite is the default and is tuned for the single-node deployment model (WAL,
busy timeout, thread-safe connections). Any other SQLAlchemy URL can be supplied
through ``NETWATCH_DATABASE_URL`` for a multi-node deployment, but the SQLite-only
retention/migration helpers will refuse to run against it rather than silently
corrupt data.
"""
from sqlalchemy import create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from backend.core.config import settings
import logging
import os

logger = logging.getLogger("netwatch.database")

# How long a statement waits for another writer before it fails.
SQLITE_BUSY_TIMEOUT_MS = 10_000

_database_url = settings.DATABASE_URL
try:
    _url = make_url(_database_url)
    IS_SQLITE = _url.get_backend_name() == "sqlite"
except Exception:  # malformed URL: let create_engine raise the real error
    _url = None
    IS_SQLITE = _database_url.startswith("sqlite")

if IS_SQLITE:
    db_path = (_url.database if _url is not None else None) or (
        _database_url.replace("sqlite:///", "").replace("sqlite://", "")
    )
    db_dir = os.path.dirname(db_path) if db_path and db_path != ":memory:" else ""
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
        if os.name != "nt":
            try:
                os.chmod(db_dir, 0o700)
            except OSError:
                pass

    engine = create_engine(
        _database_url,
        connect_args={
            "check_same_thread": False,
            "timeout": 10.0,  # 10s busy timeout
        },
        echo=False,
    )

    @event.listens_for(engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS}")
        cursor.close()
else:
    logger.info(
        "Using non-SQLite database backend '%s'. SQLite-specific retention and "
        "migration helpers are disabled.",
        _url.get_backend_name() if _url is not None else "unknown",
    )
    engine = create_engine(_database_url, pool_pre_ping=True, echo=False)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    """Dependency for providing a fresh scoped session per API request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
