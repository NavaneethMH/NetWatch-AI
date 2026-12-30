"""
Phase 13.1 Security Hardening Tests:

1. CORS:
   - Allowed origins receive Access-Control-Allow-Origin matching the origin
   - Disallowed origins do not receive allow-origin
   - Preflight OPTIONS returns expected methods & headers
   - Credentialed CORS is preserved with specific origins (no wildcard)

2. Authentication (fail-closed, all environments):
   - Valid key -> 200 OK
   - Missing key when key is configured -> 401 Unauthorized
   - Invalid key -> 401 Unauthorized
   - No key configured (development) -> 403 Forbidden
   - No key configured (production) -> 403 Forbidden
   - Public paths (/api/health, /) remain open
   - Read endpoints require the key
   - Operator write endpoints require the key
   - Unauthorized requests cannot consume the manual-scan cooldown

3. Session cookies and WebSocket tickets:
   - Valid key -> HttpOnly session cookie -> authenticated reads
   - Invalid key -> 401
   - Logout clears the session
   - WebSocket tickets are single-use and expire

4. WebSocket authentication:
   - No configured key -> connection rejected (1008)
   - Missing/invalid credentials -> connection rejected (1008)
   - Valid header or ticket -> connection accepted

5. Rate limiting:
   - Requests beyond the configured window limit are rejected
"""

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.main import app
from backend.core.config import settings

client = TestClient(app)

VALID_KEY = "secret-test-key-123"


@pytest.fixture(autouse=True)
def _clear_client_cookies():
    """Prevent a session minted in one test from authenticating the next."""
    client.cookies.clear()
    yield
    client.cookies.clear()


# ─── 1. CORS Tests ────────────────────────────────────────────────────────────

def test_cors_allowed_origin():
    """Verify configured origin receives correct CORS headers and credentials flag."""
    origin = "http://localhost:5470"
    res = client.get("/api/health", headers={"Origin": origin})
    assert res.status_code == 200
    assert res.headers.get("access-control-allow-origin") == origin
    assert res.headers.get("access-control-allow-credentials") == "true"


def test_cors_disallowed_origin():
    """Verify unauthorized origin does NOT receive an allow-origin header authorizing it."""
    origin = "http://evil-attacker.com"
    res = client.get("/api/health", headers={"Origin": origin})
    assert res.status_code == 200
    assert res.headers.get("access-control-allow-origin") != origin
    assert res.headers.get("access-control-allow-origin") != "*"


def test_cors_preflight_options():
    """Verify preflight OPTIONS request returns required methods and headers."""
    origin = "http://localhost:5470"
    res = client.options(
        "/api/devices/scan",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "X-NetWatch-Key,Content-Type",
        },
    )
    assert res.status_code == 200
    assert res.headers.get("access-control-allow-origin") == origin
    allow_methods = res.headers.get("access-control-allow-methods", "")
    assert "POST" in allow_methods
    allow_headers = res.headers.get("access-control-allow-headers", "")
    assert "x-netwatch-key" in allow_headers.lower()


def test_cors_config_parsing_missing_and_malformed():
    """Verify Settings parses clean comma-separated origins and defaults safely when empty."""
    from backend.core.config import Settings
    import os

    # Default when env unset
    s_default = Settings()
    assert "http://localhost:5470" in s_default.CORS_ORIGINS
    assert "*" not in s_default.CORS_ORIGINS

    # Custom valid origins (legacy variable name)
    os.environ["CORS_ORIGINS"] = "https://dashboard.local, https://monitor.company.internal"
    try:
        s_custom = Settings()
        assert s_custom.CORS_ORIGINS == ["https://dashboard.local", "https://monitor.company.internal"]
    finally:
        os.environ.pop("CORS_ORIGINS", None)

    # Malformed/whitespace-heavy input
    os.environ["CORS_ORIGINS"] = "  https://site1.com , ,  https://site2.com  "
    try:
        s_malformed = Settings()
        assert s_malformed.CORS_ORIGINS == ["https://site1.com", "https://site2.com"]
    finally:
        os.environ.pop("CORS_ORIGINS", None)


def test_default_origins_follow_the_backend_port(monkeypatch):
    """With NETWATCH_PORT set and no origin list, the dashboard's own origin is allowed."""
    from backend.core.config import Settings

    monkeypatch.delenv("NETWATCH_CORS_ORIGINS", raising=False)
    monkeypatch.delenv("CORS_ORIGINS", raising=False)

    monkeypatch.delenv("NETWATCH_PORT", raising=False)
    defaults = Settings().CORS_ORIGINS
    assert "http://localhost:8470" in defaults and "http://127.0.0.1:8470" in defaults

    monkeypatch.setenv("NETWATCH_PORT", "9123")
    moved = Settings().CORS_ORIGINS
    assert "http://localhost:9123" in moved and "http://127.0.0.1:9123" in moved
    assert "http://localhost:8470" not in moved
    # The Vite dev server keeps its own port.
    assert "http://localhost:5470" in moved


# ─── 2. Authentication Tests ──────────────────────────────────────────────────

def test_configured_valid_key_allows_read(monkeypatch):
    """When API_KEY is configured, a valid X-NetWatch-Key succeeds."""
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")

    res = client.get("/api/system/current", headers={"X-NetWatch-Key": VALID_KEY})
    assert res.status_code == 200


def test_configured_missing_key_returns_401(monkeypatch):
    """When API_KEY is configured, a missing header returns 401 Unauthorized."""
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")

    res = client.get("/api/system/current")
    assert res.status_code == 401


def test_configured_invalid_key_returns_401(monkeypatch):
    """When API_KEY is configured, a wrong header returns 401 Unauthorized."""
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")

    res = client.get("/api/system/current", headers={"X-NetWatch-Key": "wrong-key"})
    assert res.status_code == 401


def test_development_without_key_fails_closed(monkeypatch):
    """Development with no configured key must deny access (no dev bypass)."""
    monkeypatch.setattr(settings, "API_KEY", "")
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")

    res = client.get("/api/system/current")
    assert res.status_code == 403
    assert "not configured" in res.json()["detail"].lower()


def test_production_without_key_fails_closed(monkeypatch):
    """Production with no configured key denies access with 403."""
    monkeypatch.setattr(settings, "API_KEY", "")
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")

    res = client.get("/api/system/current")
    assert res.status_code == 403
    assert "not configured" in res.json()["detail"].lower()


def test_public_paths_remain_open_without_key(monkeypatch):
    """Health and (when enabled) docs paths stay public even with no key."""
    monkeypatch.setattr(settings, "API_KEY", "")
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "PUBLIC_HEALTH", True)
    monkeypatch.setattr(settings, "ENABLE_DOCS", True)

    assert client.get("/api/health").status_code == 200
    assert client.get("/").status_code in (200, 404)  # root may or may not serve content
    assert client.get("/openapi.json").status_code == 200


def test_docs_hidden_when_disabled(monkeypatch):
    """Disabled docs must 404 rather than advertise the API schema."""
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)
    monkeypatch.setattr(settings, "ENABLE_DOCS", False)

    for path in ("/docs", "/redoc", "/openapi.json"):
        res = client.get(path)
        assert res.status_code == 404, path


def test_public_health_can_be_disabled(monkeypatch):
    """When NETWATCH_PUBLIC_HEALTH is off, /api/health requires authentication."""
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)
    monkeypatch.setattr(settings, "PUBLIC_HEALTH", False)

    assert client.get("/api/health").status_code == 401
    assert client.get(
        "/api/health", headers={"X-NetWatch-Key": VALID_KEY}
    ).status_code == 200


def test_read_endpoints_require_auth(monkeypatch):
    """Read-only data endpoints are protected too."""
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)

    for path in ("/api/devices", "/api/alerts", "/api/analytics/coverage"):
        assert client.get(path).status_code == 401, path
        assert client.get(path, headers={"X-NetWatch-Key": VALID_KEY}).status_code == 200, path


def test_operator_scan_requires_auth(monkeypatch):
    """POST /api/devices/scan rejects unauthenticated and invalid-key callers."""
    import backend.api.devices as devices_module

    devices_module._last_manual_scan_ts = 0.0
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)

    assert client.post("/api/devices/scan").status_code == 401
    assert client.post("/api/devices/scan", headers={"X-NetWatch-Key": "bad"}).status_code == 401
    # Cooldown must not have been consumed by the rejected attempts.
    assert devices_module._last_manual_scan_ts == 0.0


def test_operator_scan_valid_key_starts_scan(monkeypatch):
    """A valid key reaches the scan handler."""
    import backend.api.devices as devices_module

    devices_module._last_manual_scan_ts = 0.0
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)
    monkeypatch.setattr(devices_module.device_service, "trigger_manual_scan", lambda: True)

    res = client.post("/api/devices/scan", headers={"X-NetWatch-Key": VALID_KEY})
    assert res.status_code == 200
    assert res.json()["started"] is True


def test_operator_auth_acknowledge_endpoint(monkeypatch):
    """Verify POST /api/alerts/{id}/acknowledge enforces operator auth."""
    monkeypatch.setattr(settings, "API_KEY", "operator-alert-key")

    assert client.post("/api/alerts/1/acknowledge").status_code == 401
    assert client.post("/api/alerts/1/acknowledge", headers={"X-NetWatch-Key": "bad-key"}).status_code == 401

    monkeypatch.setattr(settings, "API_KEY", "")
    res_prod = client.post("/api/alerts/1/acknowledge")
    assert res_prod.status_code == 403


def test_csrf_rejects_foreign_origin_on_state_change(monkeypatch):
    """A browser-origin request from an unlisted origin is rejected on writes."""
    import backend.api.devices as devices_module

    devices_module._last_manual_scan_ts = 0.0
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)
    monkeypatch.setattr(devices_module.device_service, "trigger_manual_scan", lambda: True)

    res = client.post(
        "/api/devices/scan",
        headers={"X-NetWatch-Key": VALID_KEY, "Origin": "http://evil-attacker.com"},
    )
    assert res.status_code == 403
    assert "csrf" in res.json()["detail"].lower()


# ─── 3. Session cookies & WebSocket tickets ───────────────────────────────────

def test_session_login_sets_httponly_cookie_and_authenticates(monkeypatch):
    """A valid key is exchanged for an HttpOnly cookie that authorizes reads."""
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)

    res = client.post("/api/auth/session", json={"api_key": VALID_KEY})
    assert res.status_code == 200
    assert res.json()["auth_method"] == "cookie"

    set_cookie = res.headers.get("set-cookie", "").lower()
    assert "netwatch_session=" in set_cookie
    assert "httponly" in set_cookie
    assert "samesite=strict" in set_cookie

    # The cookie alone authorizes protected endpoints.
    assert client.get("/api/system/current").status_code == 200
    status = client.get("/api/auth/session")
    assert status.status_code == 200
    assert status.json()["authenticated"] is True
    assert status.json()["auth_method"] == "cookie"


def test_session_login_rejects_invalid_key(monkeypatch):
    """An invalid key must not mint a session."""
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)

    res = client.post("/api/auth/session", json={"api_key": "definitely-wrong"})
    assert res.status_code == 401
    assert "netwatch_session=" not in res.headers.get("set-cookie", "")


def test_session_logout_clears_access(monkeypatch):
    """DELETE /api/auth/session revokes the browser session."""
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)

    assert client.post("/api/auth/session", json={"api_key": VALID_KEY}).status_code == 200
    assert client.get("/api/system/current").status_code == 200

    assert client.delete("/api/auth/session").status_code == 200
    client.cookies.clear()
    assert client.get("/api/system/current").status_code == 401


def test_session_endpoint_validates_header_without_creating_session(monkeypatch):
    """GET /api/auth/session treats an explicit header as authoritative."""
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)

    ok = client.get("/api/auth/session", headers={"X-NetWatch-Key": VALID_KEY})
    assert ok.status_code == 200
    assert ok.json()["auth_method"] == "header"

    bad = client.get("/api/auth/session", headers={"X-NetWatch-Key": "wrong"})
    assert bad.status_code == 401


def test_ws_ticket_requires_authentication(monkeypatch):
    """Tickets cannot be minted without a valid credential."""
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)

    assert client.post("/api/auth/ws-ticket").status_code == 401
    assert client.post(
        "/api/auth/ws-ticket", headers={"X-NetWatch-Key": "wrong"}
    ).status_code == 401


def test_ws_ticket_is_single_use(monkeypatch):
    """A ticket authorizes exactly one handshake, then is rejected."""
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)

    res = client.post("/api/auth/ws-ticket", headers={"X-NetWatch-Key": VALID_KEY})
    assert res.status_code == 200
    ticket = res.json()["ticket"]
    assert res.json()["expires_in"] > 0

    with client.websocket_connect(f"/ws/telemetry?ticket={ticket}") as ws:
        snapshot = ws.receive_json()
        assert snapshot["type"] == "snapshot"

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/ws/telemetry?ticket={ticket}") as ws:
            ws.receive_text()


def test_ws_ticket_expires(monkeypatch):
    """Expired tickets fail closed."""
    import backend.core.security as security

    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)
    # A negative TTL mints an already-expired ticket without sleeping.
    monkeypatch.setattr(security, "WS_TICKET_TTL_SECONDS", -1)
    ticket, _ = security.issue_ws_ticket(security.grant_for_key())

    assert security.consume_ws_ticket(ticket) is None
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/ws/telemetry?ticket={ticket}") as ws:
            ws.receive_text()


# ─── 4. WebSocket Authentication ──────────────────────────────────────────────

def test_ws_rejected_without_configured_key(monkeypatch):
    """No configured key means the WebSocket is denied."""
    monkeypatch.setattr(settings, "API_KEY", "")

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/telemetry") as ws:
            ws.receive_text()


def test_ws_rejected_missing_or_invalid_credentials(monkeypatch):
    """Missing or invalid credentials are rejected with a policy violation."""
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/telemetry") as ws:
            ws.receive_text()

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/telemetry?ticket=wrong") as ws:
            ws.receive_text()

    # The raw operator key is NOT accepted in the URL anymore.
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/ws/telemetry?key={VALID_KEY}") as ws:
            ws.receive_text()


def test_ws_accepts_header_credential(monkeypatch):
    """Non-browser clients can authenticate the handshake with the header."""
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)

    with client.websocket_connect(
        "/ws/telemetry", headers={"X-NetWatch-Key": VALID_KEY}
    ) as ws:
        snapshot = ws.receive_json()
        assert snapshot["type"] == "snapshot"


def test_ws_accepts_session_cookie(monkeypatch):
    """Same-origin browser handshakes authenticate with the session cookie."""
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)

    assert client.post("/api/auth/session", json={"api_key": VALID_KEY}).status_code == 200
    with client.websocket_connect("/ws/telemetry") as ws:
        snapshot = ws.receive_json()
        assert snapshot["type"] == "snapshot"


def test_ws_rejects_foreign_origin_with_valid_cookie(monkeypatch):
    """A foreign page cannot ride the session cookie (cross-site WS hijacking)."""
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)
    monkeypatch.setattr(settings, "CORS_ORIGINS", ["http://localhost:5173"])

    assert client.post("/api/auth/session", json={"api_key": VALID_KEY}).status_code == 200
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/ws/telemetry", headers={"Origin": "https://evil.example"}
        ) as ws:
            ws.receive_text()

    with client.websocket_connect(
        "/ws/telemetry", headers={"Origin": "http://localhost:5173"}
    ) as ws:
        assert ws.receive_json()["type"] == "snapshot"


def test_ws_foreign_origin_does_not_burn_ticket(monkeypatch):
    """The origin check runs before a single-use ticket is consumed."""
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)
    monkeypatch.setattr(settings, "CORS_ORIGINS", ["http://localhost:5173"])

    ticket = client.post(
        "/api/auth/ws-ticket", headers={"X-NetWatch-Key": VALID_KEY}
    ).json()["ticket"]
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            f"/ws/telemetry?ticket={ticket}", headers={"Origin": "https://evil.example"}
        ) as ws:
            ws.receive_text()

    with client.websocket_connect(
        f"/ws/telemetry?ticket={ticket}", headers={"Origin": "http://localhost:5173"}
    ) as ws:
        assert ws.receive_json()["type"] == "snapshot"


# ─── 5. Rate Limiting ─────────────────────────────────────────────────────────

def test_rate_limit_blocks_after_threshold(monkeypatch):
    """The sliding-window limiter rejects requests once the cap is reached."""
    import backend.core.security as security

    monkeypatch.setattr(security, "RATE_LIMIT_MAX", 2)
    monkeypatch.setattr(security, "RATE_LIMIT_WINDOW_SECONDS", 60)

    assert security.check_rate_limit("unit-test-ip") is True
    assert security.check_rate_limit("unit-test-ip") is True
    assert security.check_rate_limit("unit-test-ip") is False
    # A different client is unaffected.
    assert security.check_rate_limit("other-ip") is True


# ─── 6. Server-side session revocation ────────────────────────────────────────

def test_logout_revokes_session_server_side(monkeypatch):
    """A logged-out token stays invalid even if the cookie is replayed."""
    from backend.core.security import SESSION_COOKIE_NAME

    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)
    assert client.post("/api/auth/session", json={"api_key": VALID_KEY}).status_code == 200
    stolen = client.cookies.get(SESSION_COOKIE_NAME)
    assert stolen

    assert client.delete("/api/auth/session").status_code == 200

    # Re-inject the exact token: the nonce was revoked server-side.
    client.cookies.set(SESSION_COOKIE_NAME, stolen)
    assert client.get("/api/system/current").status_code == 401


def test_logout_all_revokes_every_session(monkeypatch):
    """POST /api/auth/logout-all invalidates all outstanding sessions."""
    from backend.core.security import SESSION_COOKIE_NAME

    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)
    assert client.post("/api/auth/session", json={"api_key": VALID_KEY}).status_code == 200
    old_token = client.cookies.get(SESSION_COOKIE_NAME)
    assert old_token

    res = client.post(
        "/api/auth/logout-all", headers={"X-NetWatch-Key": VALID_KEY}
    )
    assert res.status_code == 200
    assert res.json()["sessions_revoked"] is True

    client.cookies.set(SESSION_COOKIE_NAME, old_token)
    assert client.get("/api/system/current").status_code == 401


def test_logout_all_requires_authentication(monkeypatch):
    """logout-all cannot be triggered anonymously."""
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)
    assert client.post("/api/auth/logout-all").status_code == 401


# ─── Origin check on auth writes ──────────────────────────────────────────────
# SameSite=Strict still sends the cookie from another port of the same host, and
# logout-all needs no body or custom header, so a browser sends it without a
# CORS preflight. The auth routes therefore check Origin/Referer like the
# operator routes do.

CONFIGURED_ORIGIN = "http://localhost:5173"
FOREIGN_ORIGIN = "http://localhost:3000"   # same site, different port


def _origins(monkeypatch):
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)
    monkeypatch.setattr(settings, "CORS_ORIGINS", [CONFIGURED_ORIGIN])


def _sign_in():
    res = client.post("/api/auth/session", json={"api_key": VALID_KEY}, headers={"Origin": CONFIGURED_ORIGIN})
    assert res.status_code == 200


def test_logout_all_from_a_foreign_origin_is_refused_and_changes_nothing(monkeypatch):
    _origins(monkeypatch)
    _sign_in()
    res = client.post("/api/auth/logout-all", headers={"Origin": FOREIGN_ORIGIN})
    assert res.status_code == 403
    assert "csrf" in res.json()["detail"].lower()
    assert client.get("/api/system/current").status_code == 200, "the session must survive"


@pytest.mark.parametrize("method, path", [
    ("POST", "/api/auth/session"),
    ("DELETE", "/api/auth/session"),
    ("POST", "/api/auth/logout-all"),
    ("POST", "/api/auth/ws-ticket"),
])
def test_auth_writes_from_a_foreign_origin_are_refused(monkeypatch, method, path):
    _origins(monkeypatch)
    _sign_in()
    body = {"api_key": VALID_KEY} if (method, path) == ("POST", "/api/auth/session") else None
    res = client.request(method, path, json=body, headers={"Origin": FOREIGN_ORIGIN})
    assert res.status_code == 403
    assert client.get("/api/system/current").status_code == 200, "a refused write changes nothing"


def test_a_foreign_referer_alone_is_refused(monkeypatch):
    _origins(monkeypatch)
    res = client.post(
        "/api/auth/logout-all",
        headers={"X-NetWatch-Key": VALID_KEY, "Referer": FOREIGN_ORIGIN + "/page"},
    )
    assert res.status_code == 403


def test_auth_writes_from_the_configured_origin_still_work(monkeypatch):
    _origins(monkeypatch)
    _sign_in()
    assert client.post("/api/auth/ws-ticket", headers={"Origin": CONFIGURED_ORIGIN}).status_code == 200
    assert client.post(
        "/api/auth/logout-all", headers={"Referer": CONFIGURED_ORIGIN + "/settings"}
    ).status_code == 200
    assert client.get("/api/system/current").status_code == 401


def test_scripts_without_origin_are_unaffected(monkeypatch):
    _origins(monkeypatch)
    key = {"X-NetWatch-Key": VALID_KEY}
    assert client.post("/api/auth/ws-ticket", headers=key).status_code == 200
    assert client.post("/api/auth/logout-all", headers=key).status_code == 200
    assert client.post("/api/auth/session", json={"api_key": VALID_KEY}).status_code == 200


def test_reading_the_session_is_not_origin_checked(monkeypatch):
    """GET changes nothing; CORS already stops a foreign page from reading it."""
    _origins(monkeypatch)
    res = client.get("/api/auth/session", headers={"X-NetWatch-Key": VALID_KEY, "Origin": FOREIGN_ORIGIN})
    assert res.status_code == 200


def test_refused_foreign_sign_ins_do_not_count_toward_the_lockout(monkeypatch):
    _origins(monkeypatch)
    monkeypatch.setattr(settings, "LOGIN_MAX_ATTEMPTS", 2)
    for _ in range(5):
        assert client.post(
            "/api/auth/session", json={"api_key": "wrong"}, headers={"Origin": FOREIGN_ORIGIN}
        ).status_code == 403
    _sign_in()


# ─── 7. Login lockout & MFA ───────────────────────────────────────────────────

def test_login_lockout_after_repeated_failures(monkeypatch):
    """Repeated bad logins temporarily lock the client out."""
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)
    monkeypatch.setattr(settings, "LOGIN_MAX_ATTEMPTS", 2)
    monkeypatch.setattr(settings, "LOGIN_LOCKOUT_SECONDS", 60)

    assert client.post("/api/auth/session", json={"api_key": "wrong"}).status_code == 401
    assert client.post("/api/auth/session", json={"api_key": "wrong"}).status_code == 401
    # Now even the correct key is refused until the lockout expires.
    locked = client.post("/api/auth/session", json={"api_key": VALID_KEY})
    assert locked.status_code == 429
    assert "Retry-After" in locked.headers


def test_totp_required_when_configured(monkeypatch):
    """Browser logins must present a valid one-time code when TOTP is enabled."""
    from backend.core.totp import generate_secret, totp_code

    secret = generate_secret()
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)
    monkeypatch.setattr(settings, "TOTP_SECRET", secret)
    monkeypatch.setattr(settings, "LOGIN_MAX_ATTEMPTS", 5)

    assert client.post("/api/auth/session", json={"api_key": VALID_KEY}).status_code == 401
    assert client.post(
        "/api/auth/session", json={"api_key": VALID_KEY, "totp_code": "000000"}
    ).status_code in (401, 429)

    ok = client.post(
        "/api/auth/session",
        json={"api_key": VALID_KEY, "totp_code": totp_code(secret)},
    )
    assert ok.status_code == 200
    assert ok.json()["mfa_required"] is True


def test_totp_code_cannot_be_replayed(monkeypatch):
    """A one-time code that already opened a session is refused a second time."""
    from backend.core.totp import generate_secret, totp_code

    secret = generate_secret()
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)
    monkeypatch.setattr(settings, "TOTP_SECRET", secret)
    monkeypatch.setattr(settings, "LOGIN_MAX_ATTEMPTS", 5)

    code = totp_code(secret)
    first = client.post("/api/auth/session", json={"api_key": VALID_KEY, "totp_code": code})
    assert first.status_code == 200

    client.cookies.clear()
    replay = client.post("/api/auth/session", json={"api_key": VALID_KEY, "totp_code": code})
    assert replay.status_code == 401


def test_match_totp_step_reports_counter():
    """match_totp_step returns the matched step, honouring the skew window."""
    from backend.core.totp import generate_secret, match_totp_step, totp_code

    secret = generate_secret()
    now = 1_700_000_000.0
    assert match_totp_step(secret, totp_code(secret, for_time=now), now=now) == int(now) // 30
    previous = totp_code(secret, for_time=now - 30)
    assert match_totp_step(secret, previous, now=now) == int(now) // 30 - 1
    assert match_totp_step(secret, totp_code(secret, for_time=now - 120), now=now) is None
    assert match_totp_step(secret, "abc", now=now) is None


# ─── 8. Key rotation grace ────────────────────────────────────────────────────

def test_previous_key_accepted_during_rotation(monkeypatch):
    """NETWATCH_API_KEY_PREVIOUS keeps the old header valid during rotation."""
    monkeypatch.setattr(settings, "API_KEY", "new-rotation-key")
    monkeypatch.setattr(settings, "API_KEY_PREVIOUS", ["old-rotation-key"])

    assert client.get(
        "/api/system/current", headers={"X-NetWatch-Key": "new-rotation-key"}
    ).status_code == 200
    assert client.get(
        "/api/system/current", headers={"X-NetWatch-Key": "old-rotation-key"}
    ).status_code == 200
    assert client.get(
        "/api/system/current", headers={"X-NetWatch-Key": "unknown"}
    ).status_code == 401
