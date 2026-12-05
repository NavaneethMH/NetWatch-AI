# -*- coding: utf-8 -*-
"""Shared pytest configuration for the NetWatch backend test-suite.

Authentication is fail-closed in every environment, so tests that exercise the
HTTP API must present a valid operator key. We install a deterministic test key
before any application module is imported, and expose it via ``TEST_API_KEY`` /
``AUTH_HEADERS`` for test modules that build their own ``TestClient``.

The rate-limit store is cleared between tests so request volume in one test
cannot leak into the next and produce spurious 429 responses.
"""
import atexit
import os
import tempfile

# Must be set before `backend.core.config` is imported anywhere.
os.environ.setdefault("NETWATCH_API_KEY", "test-suite-key")
os.environ.setdefault("NETWATCH_ENV", "development")
_TEST_DATABASE_DIR = tempfile.TemporaryDirectory(prefix="netwatch-tests-")
os.environ["NETWATCH_DATABASE_URL"] = (
    f"sqlite:///{_TEST_DATABASE_DIR.name}/netwatch.db"
)

TEST_API_KEY = os.environ["NETWATCH_API_KEY"]
AUTH_HEADERS = {"X-NetWatch-Key": TEST_API_KEY}

# These modules are standalone verification scripts (they execute at import time
# and/or require a separately running live server), not pytest suites. Keep them
# runnable directly (`python backend/tests/<file>.py`) without breaking
# `pytest backend/tests`.
collect_ignore = [
    "test_phase8_exitgate.py",
    "test_phase8_exitgate_src.py",
    "test_phase9_exitgate.py",
    "test_phase10_exitgate.py",
    "test_phase11_exitgate.py",
    "test_live_server.py",
]

import pytest  # noqa: E402

from backend.core.config import settings  # noqa: E402
from backend.core.state import state as security_state  # noqa: E402
from backend.database import models as _models  # noqa: E402,F401
from backend.database.session import Base, engine  # noqa: E402

Base.metadata.create_all(bind=engine)


def _cleanup_test_database():
    engine.dispose()
    _TEST_DATABASE_DIR.cleanup()


atexit.register(_cleanup_test_database)

# Keep the runtime settings object aligned with the env var, even if a test
# module imported the app before this conftest was evaluated.
if not settings.API_KEY:
    settings.API_KEY = TEST_API_KEY

# A developer's local backend/.env is loaded into os.environ by config import.
# Tests must not depend on it: drop the CORS variables so config-parsing tests
# observe only what they set themselves. ``settings.CORS_ORIGINS`` is already
# materialised for the running app, so the middleware keeps its configured list.
os.environ.pop("NETWATCH_CORS_ORIGINS", None)
os.environ.pop("CORS_ORIGINS", None)


@pytest.fixture(autouse=True)
def _reset_security_state():
    """Isolate rate limits, tickets, sessions, and lockout between tests."""
    security_state.reset()
    yield
    security_state.reset()
