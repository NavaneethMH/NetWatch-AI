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

3. WebSocket authentication:
   - No configured key -> connection rejected (1008)
   - Missing/invalid key -> connection rejected (1008)

4. Rate limiting:
   - Requests beyond the configured window limit are rejected
"""

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.main import app
from backend.core.config import settings

client = TestClient(app)

VALID_KEY = "secret-test-key-123"


# ─── 1. CORS Tests ────────────────────────────────────────────────────────────

def test_cors_allowed_origin():
    """Verify configured origin receives correct CORS headers and credentials flag."""
    origin = "http://localhost:5173"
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
    origin = "http://localhost:5173"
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
    assert "http://localhost:5173" in s_default.CORS_ORIGINS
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
    """Health and docs paths stay public even when no key is configured."""
    monkeypatch.setattr(settings, "API_KEY", "")
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")

    assert client.get("/api/health").status_code == 200
    assert client.get("/").status_code in (200, 404)  # root may or may not serve content
    assert client.get("/openapi.json").status_code == 200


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


# ─── 3. WebSocket Authentication ──────────────────────────────────────────────

def test_ws_rejected_without_configured_key(monkeypatch):
    """No configured key means the WebSocket is denied."""
    monkeypatch.setattr(settings, "API_KEY", "")

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/telemetry") as ws:
            ws.receive_text()


def test_ws_rejected_missing_or_invalid_key(monkeypatch):
    """Missing or invalid keys are rejected with a policy violation."""
    monkeypatch.setattr(settings, "API_KEY", VALID_KEY)

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/telemetry") as ws:
            ws.receive_text()

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/telemetry?key=wrong") as ws:
            ws.receive_text()


# ─── 4. Rate Limiting ─────────────────────────────────────────────────────────

def test_rate_limit_blocks_after_threshold(monkeypatch):
    """The sliding-window limiter rejects requests once the cap is reached."""
    import collections
    import backend.core.security as security

    monkeypatch.setattr(security, "_RATE_LIMIT_STORE", collections.defaultdict(list))
    monkeypatch.setattr(security, "RATE_LIMIT_MAX", 2)
    monkeypatch.setattr(security, "RATE_LIMIT_WINDOW_SECONDS", 60)

    assert security.check_rate_limit("unit-test-ip") is True
    assert security.check_rate_limit("unit-test-ip") is True
    assert security.check_rate_limit("unit-test-ip") is False
    # A different client is unaffected.
    assert security.check_rate_limit("other-ip") is True
