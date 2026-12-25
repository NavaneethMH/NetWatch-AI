"""The development launchers keep the dashboard on this PC unless asked otherwise.

Each test runs a copy of a batch file with the server start swapped for a print,
so nothing listens on the network while the suite runs.
"""
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(os.name != "nt", reason="batch files run on Windows only")

FRONTEND_START = "call npm.cmd run dev -- --host %VITE_HOST%"
SERVERS_BACKEND_START = 'start "NetWatch AI - Backend"'


def _run(copy: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("NETWATCH_")}
    out = subprocess.run(["cmd", "/c", str(copy), *args], env=env, capture_output=True, text=True, timeout=60)
    return out.stdout


def _frontend_probe(tmp_path: Path) -> Path:
    source = (ROOT / "run_frontend.bat").read_text(encoding="ascii")
    assert FRONTEND_START in source, "the Vite start line moved; update this test"
    copy = tmp_path / "run_frontend.bat"
    copy.write_text(source.replace(FRONTEND_START, "echo HOST=%VITE_HOST%"), encoding="ascii", newline="\r\n")
    # The launcher installs packages when node_modules is missing; there is nothing to install here.
    (tmp_path / "frontend" / "node_modules").mkdir(parents=True)
    return copy


def test_the_dashboard_dev_server_listens_on_this_pc_only_by_default(tmp_path):
    out = _run(_frontend_probe(tmp_path))
    assert "HOST=127.0.0.1" in out
    assert "this PC only" in out
    assert "0.0.0.0" not in out


def test_the_network_needs_an_explicit_option_and_shows_a_warning(tmp_path):
    out = _run(_frontend_probe(tmp_path), "--lan")
    assert "HOST=0.0.0.0" in out
    assert "WARNING: this is plain HTTP" in out


def test_an_unknown_option_does_not_open_the_network(tmp_path):
    out = _run(_frontend_probe(tmp_path), "lan")
    assert "HOST=127.0.0.1" in out


def _servers_probe(tmp_path: Path) -> Path:
    source = (ROOT / "start_servers.bat").read_text(encoding="ascii")
    assert SERVERS_BACKEND_START in source, "the backend start line moved; update this test"
    head = source.split(SERVERS_BACKEND_START)[0]
    # Stop before any window opens: report what the frontend would be given.
    head = head.replace("cls\r\n", "").replace("cls\n", "")
    copy = tmp_path / "start_servers.bat"
    copy.write_text(head + "echo LAN_ARG=[%LAN_ARG%]\r\nexit /b 0\r\n", encoding="ascii", newline="\r\n")
    return copy


def test_start_servers_keeps_the_dashboard_local_by_default(tmp_path):
    assert "LAN_ARG=[]" in _run(_servers_probe(tmp_path))


def test_start_servers_passes_the_network_option_on(tmp_path):
    assert "LAN_ARG=[--lan]" in _run(_servers_probe(tmp_path), "--lan")
    source = (ROOT / "start_servers.bat").read_text(encoding="ascii")
    assert 'run_frontend.bat" %LAN_ARG%' in source, "the frontend must receive the option"
    assert "Share http://" not in source, "no unconditional invitation to share a plain-HTTP link"
