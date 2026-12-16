# -*- coding: utf-8 -*-
"""Regression tests for the Phase 2 security fixes.

1. Live WebSockets lose access when their session is signed out, revoked
   everywhere, or expires, and revoked credentials cannot reconnect.
2. Sign-in lockout no longer lets one client lock out another on the same IP,
   and cannot be dodged by forging headers, cookies, or rotating addresses.
3. Malformed cookies are refused instead of crashing the request.
4. API responses carry browser security headers.
"""
import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock

import pytest
from fastapi import WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from backend.core import security
from backend.core import state as state_module
from backend.core.config import settings
from backend.main import app
from backend.services.broadcaster import TelemetryBroadcaster, broadcaster

KEY = "secret-test-key-123"
LIMIT = 3
WINDOW = 60


@pytest.fixture(autouse=True)
def _configured(monkeypatch):
    monkeypatch.setattr(settings, "API_KEY", KEY)
    monkeypatch.setattr(settings, "TOTP_SECRET", "")
    monkeypatch.setattr(settings, "LOGIN_MAX_ATTEMPTS", LIMIT)
    monkeypatch.setattr(settings, "LOGIN_LOCKOUT_SECONDS", WINDOW)
    monkeypatch.setattr(settings, "LOGIN_GLOBAL_MAX_ATTEMPTS", 0)
    broadcaster._active_connections.clear()
    yield
    broadcaster._active_connections.clear()


def browser(ip: str = "203.0.113.10") -> TestClient:
    """A separate browser: its own cookie jar, reaching the server from ``ip``."""
    return TestClient(app, client=(ip, 50000))


def sign_in(client: TestClient, key: str = KEY):
    return client.post("/api/auth/session", json={"api_key": key})


def signed_in(ip: str = "203.0.113.10") -> TestClient:
    client = browser(ip)
    assert sign_in(client).status_code == 200
    return client


def assert_closed(ws) -> None:
    # The ping makes a socket that is wrongly still open answer, so a regression
    # fails here instead of waiting forever for a close that never comes.
    ws.send_text("ping")
    with pytest.raises(WebSocketDisconnect) as closed:
        ws.receive_json()
    assert closed.value.code == 1008


def assert_open(ws) -> None:
    ws.send_text("ping")
    assert ws.receive_text() == "pong"


def assert_refused(client: TestClient, url: str = "/ws/telemetry", **kwargs) -> None:
    with pytest.raises(WebSocketDisconnect) as refused:
        with client.websocket_connect(url, **kwargs) as ws:
            ws.receive_json()
    assert refused.value.code == 1008


# ─── 1. WebSocket session revocation ─────────────────────────────────────────

def test_sign_out_closes_every_socket_of_that_session_only():
    mine, other = signed_in(), signed_in()
    with mine.websocket_connect("/ws/telemetry") as tab_a, \
            mine.websocket_connect("/ws/telemetry") as tab_b, \
            other.websocket_connect("/ws/telemetry") as other_tab:
        for ws in (tab_a, tab_b, other_tab):
            ws.receive_json()

        assert mine.delete("/api/auth/session").status_code == 200

        # Checked before any ping: a ping re-checks access by itself and would
        # hide a sign-out that closed nothing.
        assert len(broadcaster._active_connections) == 1
        assert_closed(tab_a)
        assert_closed(tab_b)
        assert_open(other_tab)
        assert len(broadcaster._active_connections) == 1


def test_global_sign_out_closes_every_socket():
    first, second, script = signed_in(), signed_in(), browser()
    with first.websocket_connect("/ws/telemetry") as a, \
            second.websocket_connect("/ws/telemetry") as b, \
            script.websocket_connect("/ws/telemetry", headers={"X-NetWatch-Key": KEY}) as c:
        for ws in (a, b, c):
            ws.receive_json()

        assert first.post("/api/auth/logout-all").status_code == 200

        # Access ends with the request, not when the peers process the close.
        assert len(broadcaster._active_connections) == 0
        for ws in (a, b, c):
            assert_closed(ws)


def test_socket_opened_with_a_ticket_follows_its_session():
    client = signed_in()
    ticket = client.post("/api/auth/ws-ticket").json()["ticket"]
    with client.websocket_connect(f"/ws/telemetry?ticket={ticket}") as ws:
        ws.receive_json()
        client.delete("/api/auth/session")
        assert_closed(ws)


@pytest.mark.parametrize("sign_out", ["single", "everywhere"])
def test_revoked_credentials_cannot_reconnect(sign_out):
    client = signed_in()
    cookie = client.cookies.get(security.SESSION_COOKIE_NAME)
    ticket = client.post("/api/auth/ws-ticket").json()["ticket"]
    if sign_out == "single":
        client.delete("/api/auth/session")
    else:
        client.post("/api/auth/logout-all")

    intruder = browser()
    assert_refused(intruder, f"/ws/telemetry?ticket={ticket}")
    intruder.cookies.set(security.SESSION_COOKIE_NAME, cookie)
    assert_refused(intruder)

    # A fresh sign-in still works.
    with signed_in().websocket_connect("/ws/telemetry") as ws:
        ws.receive_json()


def test_header_ticket_issued_before_global_sign_out_is_refused():
    script = browser()
    headers = {"X-NetWatch-Key": KEY}
    ticket = script.post("/api/auth/ws-ticket", headers=headers).json()["ticket"]
    script.post("/api/auth/logout-all", headers=headers)
    assert_refused(script, f"/ws/telemetry?ticket={ticket}")
    # The key itself was not revoked, so automation can reconnect with it.
    with script.websocket_connect("/ws/telemetry", headers=headers) as ws:
        ws.receive_json()


def test_socket_closes_when_its_session_expires(monkeypatch):
    client = signed_in()
    with client.websocket_connect("/ws/telemetry") as ws:
        ws.receive_json()
        later = time.time() + security.SESSION_TTL_SECONDS + 5
        monkeypatch.setattr(security.time, "time", lambda: later)
        assert_closed(ws)
        assert len(broadcaster._active_connections) == 0


@pytest.mark.anyio
async def test_broadcast_rechecks_access_before_sending():
    """Server-side enforcement does not depend on the sign-out route running."""
    hub = TelemetryBroadcaster(max_clients=5)
    allowed = {"revoked": True}
    good, revoked = AsyncMock(spec=WebSocket), AsyncMock(spec=WebSocket)
    await hub.connect(good, lambda: True)
    await hub.connect(revoked, lambda: allowed["revoked"])

    allowed["revoked"] = False
    await hub.broadcast({"type": "telemetry"})

    good.send_text.assert_awaited_once()
    revoked.send_text.assert_not_awaited()
    assert revoked.close.await_args.kwargs["code"] == 1008
    assert revoked not in hub._active_connections


@pytest.mark.anyio
async def test_session_revoked_during_the_handshake_is_not_registered():
    hub = TelemetryBroadcaster(max_clients=5)
    ws = AsyncMock(spec=WebSocket)
    assert await hub.connect(ws, lambda: False) is False
    assert ws.close.await_args.kwargs["code"] == 1008
    assert not hub._active_connections


@pytest.mark.anyio
async def test_unconfirmed_access_stops_the_stream_but_lets_the_client_retry():
    """If shared state is unreachable, fail closed without claiming a sign-out."""
    calls = []
    down = {"now": False}

    def check():
        calls.append(1)
        if down["now"]:
            raise ConnectionError("state backend down")
        return True

    hub = TelemetryBroadcaster(max_clients=5)
    sockets = [AsyncMock(spec=WebSocket) for _ in range(4)]
    for ws in sockets:
        assert await hub.connect(ws, check) is True

    down["now"] = True
    calls.clear()
    await hub.broadcast({"type": "telemetry"})
    await asyncio.sleep(0.05)

    assert not hub._active_connections
    for ws in sockets:
        ws.send_text.assert_not_awaited()
        # 1013 makes the dashboard reconnect; 1008 would ask for sign-in.
        assert ws.close.await_args.kwargs["code"] == 1013
    # One timeout settles the pass instead of one per client.
    assert len(calls) == 1


@pytest.mark.anyio
async def test_client_removed_after_a_broadcast_starts_gets_nothing():
    hub = TelemetryBroadcaster(max_clients=5)
    ws = AsyncMock(spec=WebSocket)
    await hub.connect(ws, lambda: True)
    hub.disconnect(ws)
    await hub._send_to_client_with_timeout(ws, "telemetry")
    ws.send_text.assert_not_awaited()


def test_snapshot_is_not_sent_after_a_sign_out(monkeypatch):
    """Sign out while the first snapshot is still being prepared."""
    client = signed_in()

    def sign_out_meanwhile():
        security.revoke_all_sessions()
        broadcaster.close_revoked()
        return {"type": "telemetry", "secret": True}

    monkeypatch.setattr(broadcaster, "get_latest_payload", sign_out_meanwhile)
    with client.websocket_connect("/ws/telemetry") as ws:
        assert_closed(ws)


@pytest.mark.anyio
async def test_revocation_during_a_broadcast_is_safe():
    hub = TelemetryBroadcaster(max_clients=20)
    allowed = {"all": True}
    sockets = [AsyncMock(spec=WebSocket) for _ in range(20)]
    for ws in sockets:
        await hub.connect(ws, lambda: allowed["all"])
    broadcasts = [asyncio.create_task(hub.broadcast({"n": n})) for n in range(5)]
    allowed["all"] = False
    await asyncio.gather(*(asyncio.to_thread(hub.close_revoked) for _ in range(5)), *broadcasts)
    await asyncio.sleep(0.05)
    assert not hub._active_connections
    for ws in sockets:
        ws.close.assert_awaited_once()


# ─── 2. Sign-in lockout ──────────────────────────────────────────────────────

def lock_out(client: TestClient) -> None:
    for _ in range(LIMIT):
        assert sign_in(client, "wrong").status_code == 401
    assert sign_in(client, "wrong").status_code == 429


def test_failures_on_a_shared_ip_do_not_lock_out_a_known_browser():
    known = signed_in()
    known.delete("/api/auth/session")
    attacker = browser()
    lock_out(attacker)

    assert sign_in(known).status_code == 200
    # The attacker gains nothing from that success.
    locked = sign_in(attacker, KEY)
    assert locked.status_code == 429
    assert 0 < int(locked.headers["Retry-After"]) <= WINDOW + 1


def test_known_browser_is_still_limited():
    thief = signed_in()
    lock_out(thief)
    assert sign_in(thief, KEY).status_code == 429
    # Its failures are its own: an unknown browser on the same IP is unaffected.
    assert sign_in(browser()).status_code == 200


def test_successful_sign_in_does_not_reset_the_shared_ip_count():
    attacker = browser()
    for _ in range(LIMIT - 1):
        sign_in(attacker, "wrong")
    assert sign_in(browser()).status_code == 200
    assert sign_in(attacker, "wrong").status_code == 401
    assert sign_in(attacker, "wrong").status_code == 429


@pytest.mark.parametrize("tamper", ["garbage", "unsigned", "session", "expired"])
def test_forged_device_cookies_do_not_escape_the_ip_limit(tamper):
    known = signed_in()
    token = known.cookies.get(security.DEVICE_COOKIE_NAME)
    version, body, signature = token.split(".")
    forged = {
        "garbage": "not-a-token",
        "unsigned": f"{version}.{body}.{'A' * len(signature)}",
        "session": known.cookies.get(security.SESSION_COOKIE_NAME),
        "expired": security.create_device_token(now=time.time() - security.DEVICE_TTL_SECONDS - 5),
    }[tamper]
    attacker = browser()
    lock_out(attacker)
    attacker.cookies.set(security.DEVICE_COOKIE_NAME, forged)
    assert sign_in(attacker, "wrong").status_code == 429


def test_device_cookie_grants_no_access():
    known = signed_in()
    device = known.cookies.get(security.DEVICE_COOKIE_NAME)
    other = browser()
    for name in (security.DEVICE_COOKIE_NAME, security.SESSION_COOKIE_NAME):
        other.cookies.set(name, device)
    assert other.get("/api/system/current").status_code == 401
    assert_refused(other)


def test_device_cookie_attributes():
    cookies = sign_in(browser()).headers.get_list("set-cookie")
    device = next(c for c in cookies if c.startswith(security.DEVICE_COOKIE_NAME)).lower()
    assert "httponly" in device
    assert "samesite=strict" in device
    assert "path=/api/auth" in device


def test_failed_sign_in_sets_no_device_cookie():
    assert "set-cookie" not in sign_in(browser(), "wrong").headers


def test_lockout_expires(monkeypatch):
    attacker = browser()
    lock_out(attacker)
    later = time.time() + WINDOW + 1
    monkeypatch.setattr(state_module.time, "time", lambda: later)
    assert sign_in(attacker).status_code == 200


def test_distributed_attempts_hit_the_global_cap_but_not_known_browsers(monkeypatch):
    known = signed_in("198.51.100.1")
    monkeypatch.setattr(settings, "LOGIN_GLOBAL_MAX_ATTEMPTS", 6)
    for n in range(6):
        assert sign_in(browser(f"203.0.113.{n}"), "wrong").status_code == 401
    assert sign_in(browser("203.0.113.200")).status_code == 429
    assert sign_in(known).status_code == 200
    # A legitimate sign-in must not reset the distributed counter.
    assert sign_in(browser("203.0.113.201")).status_code == 429


def test_rotating_ipv6_addresses_in_one_network_is_limited():
    codes = [
        sign_in(browser(f"2001:db8:1:1::{n:x}"), "wrong").status_code
        for n in range(1, LIMIT * security.IPV6_NETWORK_FACTOR + 2)
    ]
    assert codes[-1] == 429
    assert sign_in(browser("2001:db8:2:2::1")).status_code == 200


def test_ipv4_mapped_address_shares_the_ipv4_limit():
    lock_out(browser("192.0.2.7"))
    assert sign_in(browser("::ffff:192.0.2.7")).status_code == 429


def test_parallel_guesses_cannot_exceed_the_limit(monkeypatch):
    from backend.api import auth

    def slow_check(*_):
        time.sleep(0.02)  # widen the gap between checking and counting
        return False

    monkeypatch.setattr(auth, "_credentials_valid", slow_check)

    def guess(_):
        return sign_in(browser(), "wrong").status_code

    with ThreadPoolExecutor(12) as pool:
        codes = list(pool.map(guess, range(24)))
    assert codes.count(401) == LIMIT
    assert codes.count(429) == 24 - LIMIT


# ─── Request rate limits ─────────────────────────────────────────────────────

RATE = 5


@pytest.fixture
def low_rate(monkeypatch):
    monkeypatch.setattr(security, "RATE_LIMIT_MAX", RATE)


def exhaust(client: TestClient) -> None:
    codes = [client.get("/api/auth/session").status_code for _ in range(RATE + 1)]
    assert codes[-1] == 429


def test_busy_shared_ip_does_not_block_signed_in_or_known_browsers(low_rate):
    known = signed_in()
    exhaust(browser())
    assert known.get("/api/alerts/summary").status_code == 200
    assert known.post("/api/auth/ws-ticket").status_code == 200
    assert known.delete("/api/auth/session").status_code == 200
    assert sign_in(known).status_code == 200


def test_signed_in_browser_still_has_a_request_limit(low_rate):
    known = signed_in()
    codes = [known.get("/api/alerts/summary").status_code for _ in range(RATE + 1)]
    assert codes == [200] * RATE + [429]


@pytest.mark.parametrize("method, path", [
    ("DELETE", "/api/auth/session"), ("POST", "/api/auth/logout-all"),
])
def test_signing_out_works_even_over_the_request_limit(low_rate, method, path):
    client = signed_in()
    cookie = client.cookies.get(security.SESSION_COOKIE_NAME)
    for _ in range(RATE + 1):
        last = client.get("/api/alerts/summary")
    assert last.status_code == 429
    assert client.request(method, path).status_code == 200
    assert not security.verify_session_token(cookie)


def test_anonymous_sign_out_requests_are_still_limited(low_rate):
    codes = [browser().delete("/api/auth/session").status_code for _ in range(RATE + 1)]
    assert codes[-1] == 429


@pytest.mark.parametrize("sign_out", [("DELETE", "/api/auth/session"), ("POST", "/api/auth/logout-all")])
def test_replaying_an_ended_session_does_not_skip_the_limit(low_rate, sign_out):
    client = signed_in()
    cookie = client.cookies.get(security.SESSION_COOKIE_NAME)
    client.request(*sign_out)
    codes = []
    for _ in range(RATE + 1):
        replay = browser("198.51.100.9")
        replay.cookies.set(security.SESSION_COOKIE_NAME, cookie)
        codes.append(replay.delete("/api/auth/session").status_code)
    assert codes[-1] == 429


def test_one_busy_ipv6_host_does_not_use_up_its_networks_allowance(low_rate):
    noisy = browser("2001:db8:1:1::1")
    for _ in range(RATE * security.IPV6_NETWORK_FACTOR + 5):
        noisy.get("/api/alerts/summary")
    assert sign_in(browser("2001:db8:1:1::2")).status_code == 200


def test_key_guesses_on_the_websocket_are_rate_limited(low_rate):
    guesser = browser()
    for _ in range(RATE):
        assert_refused(guesser, headers={"X-NetWatch-Key": "wrong"})
    # Over the limit even the right key is refused, so guessing learns nothing.
    assert_refused(guesser, headers={"X-NetWatch-Key": KEY})
    # Sessions and tickets from the same address are unaffected.
    session, _ = security.create_session_token()
    guesser.cookies.set(security.SESSION_COOKIE_NAME, session)
    with guesser.websocket_connect("/ws/telemetry") as ws:
        ws.receive_json()


def test_rotating_ipv6_addresses_does_not_reset_the_request_limit(low_rate):
    total = RATE * security.IPV6_NETWORK_FACTOR
    codes = [
        browser(f"2001:db8:1:1::{n:x}").get("/api/alerts/summary").status_code
        for n in range(1, total + 2)
    ]
    assert codes == [401] * total + [429]


# ─── 3. Client addresses behind proxies ──────────────────────────────────────

def via_proxy(forwarded: str, peer: str = "127.0.0.1") -> TestClient:
    """The app as the launcher runs it, reached from ``peer``."""
    wrapped = ProxyHeadersMiddleware(app, trusted_hosts=settings.TRUSTED_PROXIES)
    return TestClient(wrapped, client=(peer, 50000), headers={"X-Forwarded-For": forwarded})


def test_lan_clients_behind_the_dashboard_proxy_are_limited_separately():
    lock_out(via_proxy("192.168.1.20"))
    assert sign_in(via_proxy("192.168.1.21")).status_code == 200


def test_spoofed_forwarded_entries_do_not_escape_the_limit():
    # The proxy appends the real address last; everything before it is claimed.
    for n in range(LIMIT):
        assert sign_in(via_proxy(f"10.9.9.{n}, 192.168.1.20"), "wrong").status_code == 401
    assert sign_in(via_proxy("10.9.9.99, 192.168.1.20"), "wrong").status_code == 429


def test_forwarded_header_from_an_untrusted_peer_is_ignored():
    for n in range(LIMIT):
        assert sign_in(via_proxy(f"10.9.9.{n}", peer="192.168.1.20"), "wrong").status_code == 401
    assert sign_in(via_proxy("10.9.9.99", peer="192.168.1.20"), "wrong").status_code == 429


def test_legacy_trust_flag_no_longer_believes_the_first_entry(monkeypatch):
    monkeypatch.setattr(security, "_TRUST_PROXY_HEADERS", True)
    for n in range(LIMIT):
        sign_in(via_proxy(f"10.9.9.{n}, 192.168.1.20"), "wrong")
    assert sign_in(via_proxy("10.9.9.99, 192.168.1.20"), "wrong").status_code == 429


def test_launcher_passes_the_trusted_proxy_list(monkeypatch):
    from backend import run

    seen = {}
    monkeypatch.setattr(run.uvicorn, "run", lambda *args, **kwargs: seen.update(kwargs))
    monkeypatch.setattr(settings, "TRUSTED_PROXIES", ["10.0.0.5"])
    run.main()
    assert seen["forwarded_allow_ips"] == ["10.0.0.5"]


@pytest.mark.parametrize("raw, expected", [
    (None, ["127.0.0.1"]),
    ("", ["127.0.0.1"]),
    ("10.0.0.5, 10.1.0.0/16", ["10.0.0.5", "10.1.0.0/16"]),
    ("*", ["127.0.0.1"]),
    ("*, 10.0.0.5", ["10.0.0.5"]),
    ("0.0.0.0/0, ::/0, 10.0.0.5", ["10.0.0.5"]),
    ("0.0.0.0/00, 0.0.0.0/0.0.0.0, ::/00, 10.0.0.5", ["10.0.0.5"]),
])
def test_trusted_proxy_setting(monkeypatch, raw, expected):
    """A wildcard would believe any client's claimed address, so it is refused."""
    from backend.core.config import Settings

    monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)
    if raw is None:
        monkeypatch.delenv("NETWATCH_TRUSTED_PROXIES", raising=False)
    else:
        monkeypatch.setenv("NETWATCH_TRUSTED_PROXIES", raw)
    assert Settings().TRUSTED_PROXIES == expected


# ─── 4. Malformed input and response headers ─────────────────────────────────

@pytest.mark.parametrize("value", ["v1.\xe9.x", "v1.abc.\xe9", "v1..", "...", "v1.abc"])
@pytest.mark.parametrize("name", ["SESSION_COOKIE_NAME", "DEVICE_COOKIE_NAME"])
def test_malformed_cookies_are_refused_not_fatal(name, value):
    cookie = f"{getattr(security, name)}={value}".encode("latin-1")
    client = browser()
    assert client.get("/api/system/current", headers={"Cookie": cookie}).status_code == 401
    assert client.post(
        "/api/auth/session", json={"api_key": "wrong"}, headers={"Cookie": cookie}
    ).status_code == 401
    assert client.delete("/api/auth/session", headers={"Cookie": cookie}).status_code == 200


@pytest.mark.parametrize("path, status", [("/api/health", 200), ("/api/system/current", 401)])
def test_api_responses_carry_security_headers(path, status):
    res = browser().get(path)
    assert res.status_code == status
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["x-frame-options"] == "DENY"
    assert res.headers["referrer-policy"] == "no-referrer"
    assert res.headers["cache-control"] == "no-store"
    assert "default-src 'none'" in res.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in res.headers["content-security-policy"]


def test_interactive_docs_keep_working(monkeypatch):
    """The docs page loads its own scripts, so it only gets framing protection."""
    monkeypatch.setattr(settings, "ENABLE_DOCS", True)
    res = browser().get("/docs")
    assert res.status_code == 200
    assert res.headers["content-security-policy"] == "frame-ancestors 'none'"
