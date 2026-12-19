"""Tests, test scripts and previews must never fall back to the operator's database."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from backend.core.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]
TESTS = Path(__file__).resolve().parent


def _settings_in_fresh_process(env_overrides: dict) -> subprocess.CompletedProcess:
    """Read the database setting in a process that has never imported pytest."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("NETWATCH_")}
    env.update({"PYTHONPATH": str(REPO_ROOT), "NETWATCH_API_KEY": "guard-test-key"})
    env.update(env_overrides)
    code = "from backend.core.config import settings; print(settings.DATABASE_URL)"
    return subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)


def test_a_context_that_requires_a_database_stops_without_one(monkeypatch):
    monkeypatch.delenv("NETWATCH_DATABASE_URL", raising=False)
    monkeypatch.setenv("NETWATCH_REQUIRE_DATABASE_URL", "1")
    with pytest.raises(RuntimeError, match="NETWATCH_DATABASE_URL is not set"):
        Settings()


def test_pytest_never_falls_back_to_the_real_database(monkeypatch):
    monkeypatch.delenv("NETWATCH_DATABASE_URL", raising=False)
    monkeypatch.delenv("NETWATCH_REQUIRE_DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="NETWATCH_DATABASE_URL is not set"):
        Settings()


def test_a_named_database_is_used_when_one_is_required(monkeypatch, tmp_path):
    named = f"sqlite:///{tmp_path.as_posix()}/named.db"
    monkeypatch.setenv("NETWATCH_DATABASE_URL", named)
    monkeypatch.setenv("NETWATCH_REQUIRE_DATABASE_URL", "1")
    assert Settings().DATABASE_URL == named


def test_production_keeps_its_configured_database(tmp_path):
    named = f"sqlite:///{tmp_path.as_posix()}/production.db"
    out = _settings_in_fresh_process({"NETWATCH_ENV": "production", "NETWATCH_DATABASE_URL": named})
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == named


def test_the_app_alone_still_uses_the_default_file():
    # A blank variable also keeps backend/.env from supplying a value.
    out = _settings_in_fresh_process({"NETWATCH_ENV": "production", "NETWATCH_DATABASE_URL": ""})
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().replace("\\", "/").endswith("backend/database/netwatch.db")


def test_the_guard_flag_stops_the_app_outside_pytest():
    out = _settings_in_fresh_process({"NETWATCH_DATABASE_URL": "", "NETWATCH_REQUIRE_DATABASE_URL": "1"})
    assert out.returncode != 0
    assert "NETWATCH_DATABASE_URL is not set" in out.stderr


def test_a_standalone_script_cannot_lose_its_temporary_database():
    code = (
        "import os; from backend.tests.isolated_db import use_temporary_database; use_temporary_database();"
        "os.environ['NETWATCH_DATABASE_URL'] = '';"
        "import backend.core.config"
    )
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode != 0
    assert "NETWATCH_DATABASE_URL is not set" in out.stderr


def _first_line(source: str, pattern: str) -> int:
    match = re.search(pattern, source, re.MULTILINE)
    return source.count("\n", 0, match.start()) if match else -1


@pytest.mark.parametrize("script", ["test_phase8_exitgate.py", "smoke_phase9.py"])
def test_scripts_that_write_isolate_themselves_first(script):
    source = (TESTS / script).read_text(encoding="utf-8")
    isolate = _first_line(source, r"^use_temporary_database\(\)")
    backend_import = _first_line(source, r"^\s*(from|import) backend\.(?!tests\b)")
    assert isolate != -1, f"{script} never calls use_temporary_database()"
    assert backend_import == -1 or isolate < backend_import


def test_the_phase9_exit_gate_reads_only_a_named_database():
    source = (TESTS / "test_phase9_exitgate.py").read_text(encoding="utf-8")
    guard = _first_line(source, r"""^os\.environ\["NETWATCH_REQUIRE_DATABASE_URL"\] = "1\"""")
    backend_import = _first_line(source, r"^\s*(from|import) backend\.")
    assert guard != -1 and guard < backend_import
