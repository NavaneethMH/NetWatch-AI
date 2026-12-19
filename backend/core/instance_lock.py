"""One NetWatch process per database.

A second process would interleave its samples with the first, and restoring a
backup under a running server would corrupt it. The operating system drops the
lock when the process ends, even after a crash, so it can never go stale.
"""
from __future__ import annotations

import os
from typing import IO, Optional

from sqlalchemy.engine import make_url

from backend.core.config import BASE_DIR, settings

# Past the end of the file, so others can still read the process ID at the start.
_LOCK_OFFSET = 1 << 30


class AlreadyRunningError(RuntimeError):
    """Another process holds the lock."""


def lock_path(database_url: Optional[str] = None) -> str:
    """Lock file for a database: beside the file for SQLite, else in the backend folder."""
    url = make_url(database_url or settings.DATABASE_URL)
    if url.get_backend_name() == "sqlite" and url.database and url.database != ":memory:":
        return f"{url.database}.lock"
    return str(BASE_DIR / "netwatch.lock")


def _lock(handle: IO[str]) -> None:
    if os.name == "nt":
        import msvcrt

        handle.seek(_LOCK_OFFSET)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


class InstanceLock:
    """Use as a context manager. Raises AlreadyRunningError when it is taken."""

    def __init__(self, path: Optional[str] = None):
        self.path = path or lock_path()
        self._handle: Optional[IO[str]] = None

    def acquire(self) -> "InstanceLock":
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        handle = open(self.path, "a+", encoding="ascii")
        try:
            _lock(handle)
        except OSError as exc:
            handle.seek(0)
            owner = handle.read(20).strip() or "unknown"
            handle.close()
            raise AlreadyRunningError(
                f"Another NetWatch process (PID {owner}) is already using this database. "
                "Stop it first."
            ) from exc
        handle.seek(0)
        handle.truncate()
        handle.write(str(os.getpid()))
        handle.flush()
        self._handle = handle
        return self

    def release(self) -> None:
        # Closing drops the lock. The file stays: removing it could race a new owner.
        if self._handle is not None:
            self._handle.close()
            self._handle = None

    def __enter__(self) -> "InstanceLock":
        return self.acquire()

    def __exit__(self, *_exc) -> None:
        self.release()
