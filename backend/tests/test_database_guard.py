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


def _scripts_that_can_run_directly() -> list[str]:
    """Files under backend/tests that run outside pytest and import the backend."""
    from backend.tests.conftest import collect_ignore

    found = []
    for path in sorted(TESTS.glob("*.py")):
        if path.name in {"conftest.py", "isolated_db.py", "__init__.py"}:
            continue
        source = path.read_text(encoding="utf-8")
        runs_as_script = _first_line(source, r"^if __name__ == ['\"]__main__['\"]") != -1
        direct = not path.name.startswith("test_") or path.name in collect_ignore or runs_as_script
        if direct and _first_line(source, r"^\s*(from|import) backend\.(?!tests\b)") != -1:
            found.append(path.name)
    return found


def test_the_script_scan_finds_the_known_scripts():
    scripts = _scripts_that_can_run_directly()
    assert {"test_phase8_exitgate.py", "smoke_phase9.py", "smoke_phase8.py",
            "check_query_plans.py", "test_retention_isolated.py"} <= set(scripts)


@pytest.mark.parametrize("script", _scripts_that_can_run_directly())
def test_every_script_run_directly_chooses_its_database_first(script):
    """A temporary database, or a refusal unless one is named, before any backend import.

    Without this a script run by hand would use whatever backend/.env selects, which
    can be the production database.
    """
    source = (TESTS / script).read_text(encoding="utf-8")
    guard = _first_line(
        source,
        r"^\s*(use_temporary_database\(\)|require_named_database\(\)"
        r"|os\.environ\[\"NETWATCH_REQUIRE_DATABASE_URL\"\] = \"1\")",
    )
    backend_import = _first_line(source, r"^\s*(from|import) backend\.(?!tests\b)")
    assert guard != -1, f"{script} imports the backend without choosing a database first"
    assert guard < backend_import, f"{script} imports the backend before choosing a database"


def test_a_script_that_studies_real_data_stops_without_a_named_database():
    code = (
        "from backend.tests.isolated_db import require_named_database; require_named_database();"
        "import backend.core.config"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("NETWATCH_")}
    env.update({"PYTHONPATH": str(REPO_ROOT), "NETWATCH_DATABASE_URL": "", "NETWATCH_ENV": "production"})
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode != 0
    assert "NETWATCH_DATABASE_URL is not set" in out.stderr


def test_the_phase9_exit_gate_reads_only_a_named_database():
    source = (TESTS / "test_phase9_exitgate.py").read_text(encoding="utf-8")
    guard = _first_line(source, r"""^os\.environ\["NETWATCH_REQUIRE_DATABASE_URL"\] = "1\"""")
    backend_import = _first_line(source, r"^\s*(from|import) backend\.")
    assert guard != -1 and guard < backend_import


# ─── Development never shares the production database ─────────────────────────

def _resolve_in_fresh_process(env_overrides: dict) -> subprocess.CompletedProcess:
    """Database URL and role, read in a process that never imported pytest.

    Every database variable is given explicitly, blank when unused, so backend/.env
    cannot supply one.
    """
    env = {k: v for k, v in os.environ.items() if not k.startswith("NETWATCH_")}
    env.update({
        "PYTHONPATH": str(REPO_ROOT),
        "NETWATCH_API_KEY": "guard-test-key",
        "NETWATCH_DATABASE_URL": "",
        "NETWATCH_DEV_DATABASE_URL": "",
        "NETWATCH_REQUIRE_DATABASE_URL": "",
    })
    env.update(env_overrides)
    code = "from backend.core.config import settings; print(settings.DATABASE_ROLE); print(settings.DATABASE_URL)"
    return subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)


def test_development_uses_its_own_named_database(tmp_path):
    development = f"sqlite:///{tmp_path.as_posix()}/dev.db"
    production = f"sqlite:///{tmp_path.as_posix()}/production.db"
    out = _resolve_in_fresh_process({
        "NETWATCH_ENV": "development",
        "NETWATCH_DEV_DATABASE_URL": development,
        "NETWATCH_DATABASE_URL": production,
    })
    assert out.returncode == 0, out.stderr
    assert out.stdout.split() == ["development", development], "the production setting is ignored"


def test_development_refuses_to_start_without_its_own_database():
    out = _resolve_in_fresh_process({"NETWATCH_ENV": "development"})
    assert out.returncode != 0
    assert "NETWATCH_DEV_DATABASE_URL is not set" in out.stderr


def test_development_never_falls_back_to_the_production_setting(tmp_path):
    out = _resolve_in_fresh_process({
        "NETWATCH_ENV": "development",
        "NETWATCH_DATABASE_URL": f"sqlite:///{tmp_path.as_posix()}/production.db",
    })
    assert out.returncode != 0
    assert "NETWATCH_DEV_DATABASE_URL is not set" in out.stderr


def test_development_refuses_the_production_default_file():
    default = (REPO_ROOT / "backend" / "database" / "netwatch.db").as_posix()
    out = _resolve_in_fresh_process({
        "NETWATCH_ENV": "development",
        # Written differently from the default, to prove paths are compared, not text.
        "NETWATCH_DEV_DATABASE_URL": "sqlite:///" + default.replace("/", "\\").upper(),
    })
    assert out.returncode != 0
    assert "leads to the production database" in out.stderr


def test_development_refuses_the_configured_production_database(tmp_path):
    production = tmp_path / "production.db"
    out = _resolve_in_fresh_process({
        "NETWATCH_ENV": "development",
        "NETWATCH_DATABASE_URL": f"sqlite:///{production.as_posix()}",
        "NETWATCH_DEV_DATABASE_URL": f"sqlite:///{(tmp_path / 'sub' / '..' / 'production.db').as_posix()}",
    })
    assert out.returncode != 0
    assert "leads to the production database" in out.stderr


def test_production_reports_its_role_and_keeps_its_default():
    out = _resolve_in_fresh_process({"NETWATCH_ENV": "production"})
    assert out.returncode == 0, out.stderr
    role, url = out.stdout.split()
    assert role == "production"
    assert url.replace("\\", "/").endswith("backend/database/netwatch.db")


def test_a_preview_still_needs_a_named_database():
    out = _resolve_in_fresh_process({"NETWATCH_ENV": "development", "NETWATCH_REQUIRE_DATABASE_URL": "1"})
    assert out.returncode != 0
    assert "NETWATCH_DATABASE_URL is not set" in out.stderr


@pytest.mark.skipif(os.name != "nt", reason="batch files run on Windows only")
def test_the_development_launcher_names_a_database_outside_the_project(tmp_path):
    """Run run_backend.bat's own settings, with the server start swapped for a print."""
    source = (REPO_ROOT / "run_backend.bat").read_text(encoding="utf-8")
    start = 'if exist "venv\\Scripts\\python.exe" ('
    assert start in source, "the launcher's server start moved; update this test"
    probe = source.split(start)[0] + "echo ENV=%NETWATCH_ENV%\r\necho DEV=%NETWATCH_DEV_DATABASE_URL%\r\n"
    copy = tmp_path / "run_backend.bat"  # no backend\.env beside it, like a fresh checkout
    copy.write_text(probe, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("NETWATCH_")}
    out = subprocess.run(["cmd", "/c", str(copy)], env=env, capture_output=True, text=True, timeout=60)
    lines = dict(line.split("=", 1) for line in out.stdout.splitlines() if "=" in line)
    assert lines["ENV"] == "development"
    development = lines["DEV"]
    local = os.environ["LOCALAPPDATA"].replace("\\", "/")
    assert development == f"sqlite:///{local}/NetWatch/dev/netwatch-dev.db"
    assert "onedrive" not in development.lower()
    resolved = _resolve_in_fresh_process({"NETWATCH_ENV": "development", "NETWATCH_DEV_DATABASE_URL": development})
    assert resolved.returncode == 0, resolved.stderr
    assert resolved.stdout.split()[0] == "development"


@pytest.mark.skipif(os.name != "nt", reason="batch files run on Windows only")
def test_the_development_launcher_keeps_a_database_named_by_the_operator(tmp_path):
    source = (REPO_ROOT / "run_backend.bat").read_text(encoding="utf-8")
    probe = source.split('if exist "venv\\Scripts\\python.exe" (')[0] + "echo DEV=%NETWATCH_DEV_DATABASE_URL%\r\n"
    copy = tmp_path / "run_backend.bat"
    copy.write_text(probe, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("NETWATCH_")}
    env["NETWATCH_DEV_DATABASE_URL"] = "sqlite:///D:/elsewhere/dev.db"
    out = subprocess.run(["cmd", "/c", str(copy)], env=env, capture_output=True, text=True, timeout=60)
    assert "DEV=sqlite:///D:/elsewhere/dev.db" in out.stdout


@pytest.mark.skipif(os.name != "nt", reason="batch files run on Windows only")
def test_the_development_launcher_leaves_a_backend_env_choice_to_the_backend(tmp_path):
    source = (REPO_ROOT / "run_backend.bat").read_text(encoding="utf-8")
    probe = source.split('if exist "venv\\Scripts\\python.exe" (')[0] + "echo DEV=[%NETWATCH_DEV_DATABASE_URL%]\r\n"
    copy = tmp_path / "run_backend.bat"
    copy.write_text(probe, encoding="utf-8")
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / ".env").write_text("NETWATCH_DEV_DATABASE_URL=sqlite:///D:/x/dev.db\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("NETWATCH_")}
    out = subprocess.run(["cmd", "/c", str(copy)], env=env, capture_output=True, text=True, timeout=60)
    assert "DEV=[]" in out.stdout, "the launcher must not override the value in backend\\.env"


# ─── The backup tool says which database it acts on ────────────────────────────

def _tool(args: list[str], env_overrides: dict) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith("NETWATCH_")}
    env.update({
        "PYTHONPATH": str(REPO_ROOT),
        "NETWATCH_DATABASE_URL": "",
        "NETWATCH_DEV_DATABASE_URL": "",
        "NETWATCH_REQUIRE_DATABASE_URL": "",
    })
    env.update(env_overrides)
    return subprocess.run([sys.executable, "-m", "backend.tools.database", *args],
                          env=env, capture_output=True, text=True, timeout=120, cwd=str(REPO_ROOT))


def _make_netwatch_database(path: Path) -> None:
    import sqlite3

    conn = sqlite3.connect(path)
    for table in ("system_metrics", "network_metrics", "latency_metrics", "alerts", "devices"):
        conn.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)")
    conn.execute("INSERT INTO devices DEFAULT VALUES")
    conn.commit()
    conn.close()


def test_the_backup_tool_acts_only_on_the_database_it_was_given(tmp_path):
    source = tmp_path / "named.db"
    _make_netwatch_database(source)
    out = _tool(["--database", str(source), "backup", "--to", str(tmp_path / "saved")],
                {"NETWATCH_ENV": "production"})
    assert out.returncode == 0, out.stderr
    assert f"Database: {source.resolve()} (named with --database)" in out.stdout
    assert len(list((tmp_path / "saved").glob("netwatch-*.db"))) == 1


def test_the_backup_tool_takes_the_database_after_the_command_too(tmp_path):
    source = tmp_path / "named.db"
    _make_netwatch_database(source)
    out = _tool(["backup", "--database", str(source), "--to", str(tmp_path / "saved")],
                {"NETWATCH_ENV": "development"})
    assert out.returncode == 0, out.stderr
    assert "(named with --database)" in out.stdout


def test_the_backup_tool_refuses_a_development_shell_without_a_database():
    out = _tool(["backup"], {"NETWATCH_ENV": "development"})
    assert out.returncode != 0
    assert "--database" in out.stderr
    assert "Traceback" not in out.stderr


def test_the_backup_tool_names_the_production_database_it_will_read(tmp_path):
    production = tmp_path / "production.db"
    _make_netwatch_database(production)
    out = _tool(["backup", "--to", str(tmp_path / "saved")],
                {"NETWATCH_ENV": "production", "NETWATCH_DATABASE_URL": f"sqlite:///{production.as_posix()}"})
    assert out.returncode == 0, out.stderr
    assert "(production database)" in out.stdout
    assert str(production) in out.stdout.replace("/", "\\") or production.as_posix() in out.stdout


def test_verify_works_in_any_shell_because_it_names_its_own_file(tmp_path):
    """verify reads only the file it is given, so it needs no database selection."""
    checked = tmp_path / "checked.db"
    _make_netwatch_database(checked)
    out = _tool(["verify", str(checked)], {"NETWATCH_ENV": "development"})
    assert out.returncode == 0, out.stderr
    assert "is intact" in out.stdout and "devices 1" in out.stdout


def test_verify_of_a_missing_file_fails_cleanly(tmp_path):
    out = _tool(["verify", str(tmp_path / "missing.db")], {"NETWATCH_ENV": "development"})
    assert out.returncode == 1
    assert "No such file" in out.stderr and "Traceback" not in out.stderr


def test_restore_of_a_damaged_backup_is_refused_and_changes_nothing(tmp_path):
    target = tmp_path / "target.db"
    _make_netwatch_database(target)
    before = target.read_bytes()
    damaged = tmp_path / "damaged.db"
    damaged.write_bytes(b"not a database" * 100)
    out = _tool(["--database", str(target), "restore", str(damaged)], {"NETWATCH_ENV": "production"})
    assert out.returncode == 1
    assert target.read_bytes() == before
