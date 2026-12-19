"""Database schema migrations for NetWatch AI.

Each step is safe to repeat and keeps every row. A failed step raises, so the
app does not run against a schema it does not understand.
"""
import logging
import os
import sqlite3
from typing import Optional

from sqlalchemy.engine import make_url

from backend.core.config import settings

logger = logging.getLogger("netwatch.database.migrations")

# Stored in PRAGMA user_version. Raise it whenever a step is added.
SCHEMA_VERSION = 1

# Exact copies of another index, or the leading column of a wider one. Each was
# updated on every insert and never helped a query.
_REDUNDANT_INDEXES = (
    "ix_system_metrics_ts",
    "ix_network_metrics_ts",
    "ix_interface_metrics_interface_name",
    "ix_latency_metrics_target",
    "ix_protocol_metrics_interface",
)


def _columns(cur: sqlite3.Cursor, table: str) -> list[str]:
    return [row[1] for row in cur.execute(f"PRAGMA table_info({table})")]


def _migrate(cur: sqlite3.Cursor) -> None:
    alert_cols = _columns(cur, "alerts")
    if alert_cols and "evidence" not in alert_cols:
        cur.execute("ALTER TABLE alerts ADD COLUMN evidence TEXT")
        logger.info("Added evidence column to alerts.")

    protocol_cols = _columns(cur, "protocol_metrics")
    if protocol_cols and "non_ip_packets" not in protocol_cols:
        # Rows from before this column hold IP frames only, so 0 is exact.
        cur.execute("ALTER TABLE protocol_metrics ADD COLUMN non_ip_packets INTEGER NOT NULL DEFAULT 0")
        logger.info("Added non_ip_packets column to protocol_metrics.")

    for index in _REDUNDANT_INDEXES:
        cur.execute(f"DROP INDEX IF EXISTS {index}")


def run_migrations(db_path: Optional[str] = None) -> None:
    """Bring the configured (or given) SQLite database up to the current schema."""
    if db_path is None:
        url = make_url(settings.DATABASE_URL)
        if url.get_backend_name() != "sqlite":
            logger.info("Skipping SQLite migrations: the configured database is not SQLite.")
            return
        db_path = url.database

    if not db_path or not os.path.exists(db_path):
        logger.info("No database file yet; nothing to migrate.")
        return

    conn = sqlite3.connect(db_path, timeout=10.0, isolation_level=None)
    try:
        cur = conn.cursor()
        version = cur.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            logger.warning(
                "The database was last used by a newer NetWatch (schema %d, this one knows %d). "
                "Restore a backup from before the upgrade if anything looks wrong.",
                version, SCHEMA_VERSION,
            )
            return
        cur.execute("BEGIN IMMEDIATE")
        try:
            _migrate(cur)
            cur.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            cur.execute("COMMIT")
        except Exception:
            cur.execute("ROLLBACK")
            logger.exception("Migration failed on %s. No changes were kept.", db_path)
            raise
    finally:
        conn.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_migrations()
