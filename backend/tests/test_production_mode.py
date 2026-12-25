"""Serving the built dashboard, launch checks, and the real server process."""
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest
import requests
from fastapi.testclient import TestClient
from starlette.routing import Mount

from backend import main, run
from backend.core import dashboard as dashboard_module
from backend.core.config import Settings, settings

ROOT = Path(__file__).resolve().parents[2]


# ─── Dashboard files ─────────────────────────────────────────────────────────

@pytest.fixture
def dist(tmp_path):
    folder = tmp_path / "dist"
    (folder / "assets").mkdir(parents=True)
    (folder / "index.html").write_text("<!doctype html><title>NetWatch AI</title>")
    (folder / "assets" / "index-abc123.js").write_text("console.log('x');" * 200)
    (tmp_path / "secret.txt").write_text("do not serve")
    return folder


@pytest.fixture
def served(dist, monkeypatch):
    """The real app, with the dashboard mounted as in production."""
    files = dashboard_module.dashboard_files(dist)
    monkeypatch.setattr(main, "dashboard", files)
    route = Mount("/", app=files, name="dashboard")
    main.app.router.routes.append(route)
    yield TestClient(main.app)
    main.app.router.routes.remove(route)


def test_dashboard_loads_without_signing_in(served):
    page = served.get("/")
    assert page.status_code == 200 and "NetWatch AI" in page.text
    assert page.headers["cache-control"] == "no-cache", "or an update would not show up"
    policy = page.headers["content-security-policy"]
    assert "default-src 'none'" in policy and "script-src 'self'" in policy
    assert "unsafe-eval" not in policy and "http" not in policy
    assert page.headers["x-frame-options"] == "DENY"


def test_assets_are_compressed_cached_and_typed(served):
    asset = served.get("/assets/index-abc123.js")
    assert asset.headers["content-type"].startswith("text/javascript")
    assert asset.headers["content-encoding"] == "gzip"
    assert "immutable" in asset.headers["cache-control"]
    assert asset.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("path", [
    "/api/system/current", "/api/health/detailed", "/api/alerts", "/api/unknown", "/apiary",
])
def test_serving_the_dashboard_does_not_open_the_api(served, path):
    response = served.get(path)
    assert response.status_code == 401
    assert "default-src 'none'; frame-ancestors" in response.headers["content-security-policy"]


@pytest.mark.parametrize("path", [
    "/../secret.txt", "/%2e%2e/secret.txt", "/assets/..%2f..%2fsecret.txt", "/..%5csecret.txt",
    "//api/system/current", "/API/system/current", "/.env", "/assets/",
])
def test_nothing_outside_the_build_is_served(served, path):
    response = served.get(path)
    assert response.status_code in (401, 404)
    assert "do not serve" not in response.text


@pytest.mark.parametrize("path", ["/a*b", "/a%7Cb", "/a%3Cb", "/a%3Ab", "/con", "/a%00b", "/" + "a" * 300])
def test_odd_names_are_not_found_rather_than_an_error(served, path):
    assert served.get(path).status_code == 404


def test_missing_build_is_explained_and_not_fatal(tmp_path, caplog):
    assert dashboard_module.dashboard_files(tmp_path) is None
    assert "npm run build" in caplog.text


def test_dashboard_is_off_in_tests_and_development():
    assert main.dashboard is None
    assert TestClient(main.app).get("/").status_code == 404


# ─── Configuration ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("env, override, serves", [
    ("production", None, True), ("development", None, False),
    ("production", "false", False), ("development", "true", True),
])
def test_dashboard_setting_follows_the_environment(monkeypatch, env, override, serves):
    monkeypatch.setenv("NETWATCH_ENV", env)
    monkeypatch.delenv("NETWATCH_SERVE_DASHBOARD", raising=False)
    if override:
        monkeypatch.setenv("NETWATCH_SERVE_DASHBOARD", override)
    assert Settings().SERVE_DASHBOARD is serves


def test_retention_is_configurable_but_never_zero(monkeypatch):
    monkeypatch.setenv("TELEMETRY_RETENTION_DAYS", "3")
    assert Settings().TELEMETRY_RETENTION_DAYS == 3
    monkeypatch.setenv("TELEMETRY_RETENTION_DAYS", "0")
    with pytest.raises(ValueError, match="TELEMETRY_RETENTION_DAYS"):
        Settings()


def test_half_a_tls_setup_is_refused(monkeypatch):
    monkeypatch.setattr(settings, "SSL_CERTFILE", "cert.pem")
    monkeypatch.setattr(settings, "SSL_KEYFILE", "")
    with pytest.raises(SystemExit, match="plain HTTP"):
        run.check_transport("127.0.0.1")


def test_plain_http_on_the_network_is_warned_about(monkeypatch, caplog):
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(settings, "SSL_CERTFILE", "")
    monkeypatch.setattr(settings, "SSL_KEYFILE", "")
    run.check_transport("127.0.0.1")
    assert caplog.text == ""
    run.check_transport("0.0.0.0")
    assert "without HTTPS" in caplog.text


def _plain_production(monkeypatch):
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "SSL_CERTFILE", "")
    monkeypatch.setattr(settings, "SSL_KEYFILE", "")
    monkeypatch.delenv(run.ALLOW_PLAINTEXT_NETWORK, raising=False)


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.20", "my-pc", "10.0.0.5"])
def test_production_refuses_plain_http_on_the_network(monkeypatch, host):
    _plain_production(monkeypatch)
    with pytest.raises(SystemExit, match="without HTTPS in production") as refusal:
        run.check_transport(host)
    assert run.ALLOW_PLAINTEXT_NETWORK in str(refusal.value), "the message must name the override"


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.2", "localhost", "LOCALHOST", "::1", "[::1]"])
def test_production_on_this_machine_needs_no_https(monkeypatch, caplog, host):
    _plain_production(monkeypatch)
    run.check_transport(host)
    assert caplog.text == ""


def test_production_plain_http_on_the_network_needs_an_explicit_opt_in(monkeypatch, caplog):
    _plain_production(monkeypatch)
    monkeypatch.setenv(run.ALLOW_PLAINTEXT_NETWORK, "1")
    run.check_transport("0.0.0.0")
    assert "without HTTPS" in caplog.text
    monkeypatch.setenv(run.ALLOW_PLAINTEXT_NETWORK, "0")
    with pytest.raises(SystemExit):
        run.check_transport("0.0.0.0")


def test_production_with_https_may_listen_on_the_network(monkeypatch, caplog):
    _plain_production(monkeypatch)
    monkeypatch.setattr(settings, "SSL_CERTFILE", "cert.pem")
    monkeypatch.setattr(settings, "SSL_KEYFILE", "key.pem")
    run.check_transport("0.0.0.0")
    assert caplog.text == ""


def test_the_launcher_refuses_before_starting_the_server(monkeypatch):
    _plain_production(monkeypatch)
    monkeypatch.setenv("NETWATCH_HOST", "0.0.0.0")
    started = []
    monkeypatch.setattr(run.uvicorn, "run", lambda *a, **k: started.append(k))
    with pytest.raises(SystemExit):
        run.main()
    assert started == [], "uvicorn must not start after the refusal"


# ─── The real process ────────────────────────────────────────────────────────

def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def launch(tmp_path):
    """Starts ``python -m backend.run`` on a temporary database with a throwaway key."""
    started = []

    def start(**extra):
        port = _free_port()
        env = {
            **os.environ,
            "NETWATCH_ENV": "production",
            "NETWATCH_API_KEY": "throwaway-key-for-this-test-only",
            "NETWATCH_DATABASE_URL": f"sqlite:///{tmp_path.as_posix()}/netwatch.db",
            "NETWATCH_HOST": "127.0.0.1",
            "NETWATCH_PORT": str(port),
            "NETWATCH_SSL_CERTFILE": "", "NETWATCH_SSL_KEYFILE": "",
            "PING_TARGET": "127.0.0.1",
            "DEVICE_DISCOVERY_INTERVAL_SECONDS": "3600",
            "DEVICE_MAX_AUTO_SCAN_HOSTS": "1",  # no sweep of the network the test runs on
            **extra,
        }
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        log = open(tmp_path / f"server-{len(started)}.log", "w+", encoding="utf-8", errors="replace")
        process = subprocess.Popen(
            [sys.executable, "-m", "backend.run"], cwd=ROOT, env=env, creationflags=flags,
            stdout=log, stderr=subprocess.STDOUT,
        )
        started.append((process, log))
        return process, f"http://127.0.0.1:{port}", log

    yield start
    for process, log in started:
        if process.poll() is None:
            process.kill()
            process.wait()
        log.close()


def _wait_ready(process, url, timeout=45):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and process.poll() is None:
        try:
            if requests.get(f"{url}/api/health/ready", timeout=2).status_code == 200:
                return True
        except requests.ConnectionError:
            pass
        time.sleep(0.2)
    return False


def _text(log):
    log.seek(0)
    return log.read()


def test_server_starts_serves_refuses_a_second_one_and_stops_cleanly(launch, tmp_path):
    process, url, log = launch()
    assert _wait_ready(process, url), _text(log)
    key = {"X-NetWatch-Key": "throwaway-key-for-this-test-only"}
    health = requests.get(f"{url}/api/health/detailed", headers=key, timeout=5).json()
    assert health["details"]["environment"] == "production"
    assert health["details"]["worker_restarts"] == {}
    assert requests.get(f"{url}/docs", timeout=5).status_code == 404
    assert requests.get(f"{url}/api/system/current", timeout=5).status_code == 401

    second, _, second_log = launch()
    assert second.wait(timeout=45) != 0
    assert "Another NetWatch process" in _text(second_log)
    assert requests.get(f"{url}/api/health/ready", timeout=5).status_code == 200, "the first is unharmed"

    process.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGTERM)
    process.wait(timeout=30)
    output = _text(log)
    assert "TelemetryStorageWorker stopped cleanly" in output
    assert "throwaway-key" not in output, "the key must never be logged"
    assert not (tmp_path / "netwatch.db-wal").exists(), "everything is in the database file"
    conn = sqlite3.connect(tmp_path / "netwatch.db")
    assert conn.execute("SELECT COUNT(*) FROM system_metrics").fetchone()[0] >= 1
    conn.close()


def test_production_refuses_to_start_without_a_key(launch):
    process, _, log = launch(NETWATCH_API_KEY="")
    assert process.wait(timeout=45) != 0
    assert "NETWATCH_API_KEY is not configured" in _text(log)
