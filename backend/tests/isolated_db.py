# -*- coding: utf-8 -*-
"""Keeps standalone test scripts away from the operator's database.

pytest gets a temporary database from ``conftest.py``. Scripts run directly
(``python backend/tests/<file>.py``) do not, so any script that writes rows must
call :func:`use_temporary_database` before it imports anything from ``backend``.
"""
import atexit
import os
import sys
import tempfile


def use_temporary_database() -> None:
    """Point this process at a throwaway SQLite file, removed at exit."""
    if "pytest" in sys.modules:
        return  # conftest.py has already isolated the suite
    if "backend.database.session" in sys.modules:
        raise RuntimeError("Call use_temporary_database() before importing backend modules.")

    directory = tempfile.TemporaryDirectory(prefix="netwatch-script-", ignore_cleanup_errors=True)
    path = os.path.join(directory.name, "netwatch.db").replace("\\", "/")
    # A real environment variable wins over backend/.env.
    os.environ["NETWATCH_DATABASE_URL"] = f"sqlite:///{path}"
    # Should anything clear it later, stop instead of falling back to the real database.
    os.environ["NETWATCH_REQUIRE_DATABASE_URL"] = "1"

    def cleanup() -> None:
        session = sys.modules.get("backend.database.session")
        if session is not None:
            session.engine.dispose()
        directory.cleanup()

    atexit.register(cleanup)


def require_named_database() -> None:
    """For scripts that study a real database: refuse to run unless one is named.

    Set NETWATCH_DATABASE_URL to the file to read, ideally a copy. Without it the
    script stops instead of opening the production or development database.
    """
    if "backend.core.config" in sys.modules and "pytest" not in sys.modules:
        raise RuntimeError("Call require_named_database() before importing backend modules.")
    os.environ["NETWATCH_REQUIRE_DATABASE_URL"] = "1"
