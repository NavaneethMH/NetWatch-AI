# -*- coding: utf-8 -*-
"""Session and WebSocket-ticket authentication endpoints.

These routes are intentionally exempt from the global auth middleware so that
an unauthenticated browser can reach the login endpoint. Each route performs its
own authorization and rate limiting.

Security model:
- The operator key is exchanged once for a signed, HttpOnly session cookie. The
  browser never persists the raw key and JavaScript cannot read the cookie.
- When ``NETWATCH_TOTP_SECRET`` is configured, browser logins must also present a
  valid RFC 6238 one-time code, and each code is accepted only once.
  Header-key automation is unaffected.
- Repeated failed logins trigger a temporary lockout. A browser that has signed in
  before holds a signed device cookie and is counted on its own, so failures by
  others on the same IP cannot lock it out. Everyone else is counted by IP.
- Sessions are tracked server-side by nonce, so logout revokes the exact session
  and ``POST /api/auth/logout-all`` invalidates every outstanding session. Both
  also close the live WebSockets that depended on those sessions.
- WebSocket clients obtain a short-lived, single-use ticket (or rely on the
  session cookie on same-origin handshakes). The operator key is never placed in
  a URL, so it cannot leak through proxy/access logs or browser history.
"""
import threading
from typing import Optional

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from backend.core.config import settings
from backend.core.security import (
    IPV6_NETWORK_FACTOR,
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    _get_client_ip,
    _header_key_is_valid,
    auth_method,
    clear_session_cookie,
    create_session_token,
    grant_for_key,
    grant_for_session,
    ipv6_network,
    issue_ws_ticket,
    known_device_id,
    request_within_rate_limit,
    revoke_all_sessions,
    revoke_session_token,
    set_device_cookie,
    set_session_cookie,
)
from backend.core.state import state
from backend.core.totp import match_totp_step
from backend.services.broadcaster import broadcaster

router = APIRouter()

_RATE_LIMIT_HEADERS = {"Retry-After": "60"}
_GLOBAL_LOGIN_IDENTITY = "__global__"

# Checking the limit and recording the failure must not interleave, or parallel
# guesses could all pass the check before any of them is counted.
_login_lock = threading.Lock()


class SessionLoginRequest(BaseModel):
    api_key: str = Field(min_length=1, max_length=512)
    # Optional when TOTP is not configured; required when it is.
    totp_code: Optional[str] = Field(default=None, max_length=16)


def _enforce_rate_limit(request: Request) -> None:
    if not request_within_rate_limit(request):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded. Try again later.",
            headers=_RATE_LIMIT_HEADERS,
        )


def _require_configured_key() -> None:
    if not settings.API_KEY.strip():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: server authorization key is not configured.",
        )


def _session_payload(method: str) -> dict:
    return {
        "authenticated": True,
        "auth_method": method,
        "expires_in": SESSION_TTL_SECONDS if method == "cookie" else None,
        "mfa_required": bool(settings.TOTP_SECRET),
    }


def _lockout_window() -> int:
    return max(1, int(settings.LOGIN_LOCKOUT_SECONDS))


def _device_identity(device_id: str) -> str:
    return f"device:{device_id}"


def _login_limits(request: Request, device_id: Optional[str]) -> dict[str, int]:
    """The failure counters this attempt is held to, with each one's limit.

    A device cookie is only issued after a successful sign-in and cannot be
    forged, so a guesser always lands in the shared counters below it.
    """
    per_client = int(settings.LOGIN_MAX_ATTEMPTS)
    if device_id is not None:
        limits = {_device_identity(device_id): per_client}
    else:
        client_ip = _get_client_ip(request)
        limits = {
            f"ip:{client_ip}": per_client,
            _GLOBAL_LOGIN_IDENTITY: int(settings.LOGIN_GLOBAL_MAX_ATTEMPTS),
        }
        network = ipv6_network(client_ip)
        if network:
            limits[f"net:{network}"] = per_client * IPV6_NETWORK_FACTOR
    return {identity: limit for identity, limit in limits.items() if limit > 0}


def _assert_not_locked(limits: dict[str, int]) -> None:
    window = _lockout_window()
    retry_after = max(
        (
            max(1, state.login_lockout_remaining(identity, window))
            for identity, limit in limits.items()
            if state.login_failure_count(identity, window) >= limit
        ),
        default=0,
    )
    if retry_after > 0:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Try again later.",
            headers={"Retry-After": str(retry_after)},
        )


def _record_login_failure(limits: dict[str, int]) -> None:
    for identity in limits:
        state.register_login_failure(identity, _lockout_window())


# A code is valid for its own 30 s step plus one step of skew either side, so a
# claimed step must be remembered for at least that span.
_TOTP_REPLAY_TTL_SECONDS = 120


def _credentials_valid(api_key: str, totp_code: Optional[str]) -> bool:
    if not _header_key_is_valid(api_key):
        return False
    if settings.TOTP_SECRET:
        step = match_totp_step(settings.TOTP_SECRET, totp_code)
        if step is None:
            return False
        # Each one-time code is accepted once: a code seen over the shoulder,
        # in a screen share, or by a phishing proxy cannot open a second session.
        return state.claim_totp_step(step, _TOTP_REPLAY_TTL_SECONDS)
    return True


@router.post("/auth/session")
def create_session(
    payload: SessionLoginRequest,
    request: Request,
    response: Response,
) -> dict:
    """Validate credentials and mint an HttpOnly session cookie."""
    _require_configured_key()
    _enforce_rate_limit(request)

    device_id = known_device_id(request)
    limits = _login_limits(request, device_id)
    with _login_lock:
        _assert_not_locked(limits)
        valid = _credentials_valid(payload.api_key, payload.totp_code)
        if not valid:
            _record_login_failure(limits)
    if not valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication failed: invalid operator key or one-time code.",
        )

    # Only this browser's own counter is cleared. Clearing a shared one would
    # hand a guesser on the same IP fresh attempts whenever someone signs in.
    if device_id is not None:
        state.clear_login_failures(_device_identity(device_id))
    token, _ttl = create_session_token()
    set_session_cookie(response, token, request)
    set_device_cookie(response, device_id, request)
    return _session_payload("cookie")


@router.get("/auth/session")
def get_session(request: Request) -> dict:
    """Report whether the caller currently holds a valid session or key.

    An explicitly supplied ``X-NetWatch-Key`` header is authoritative, which lets
    the UI validate a candidate key without disturbing an existing session.
    """
    _require_configured_key()
    _enforce_rate_limit(request)

    header_key = request.headers.get("X-NetWatch-Key")
    if header_key is not None:
        if not _header_key_is_valid(header_key):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication failed: invalid operator key.",
            )
        return _session_payload("header")

    method = auth_method(request)
    if method is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required: missing or invalid credentials.",
        )
    return _session_payload(method)


@router.delete("/auth/session")
def delete_session(request: Request, response: Response) -> dict:
    """Revoke the presented session, close its live streams, and clear the cookie.

    Succeeds even if already logged out, so a stale cookie cannot wedge the UI.
    Only requests without a live session are rate limited: refusing a real
    sign-out would leave the session usable.
    """
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if grant_for_session(token) is not None and revoke_session_token(token):
        broadcaster.close_revoked()
    else:
        _enforce_rate_limit(request)
    clear_session_cookie(response, request)
    return {"authenticated": False}


@router.post("/auth/logout-all")
def logout_all(request: Request, response: Response) -> dict:
    """Invalidate every outstanding session and live stream (all browsers/devices).

    Streams opened with the operator key are closed too, but the key stays valid,
    so automation can reconnect. Rotate the key to revoke it.
    """
    _require_configured_key()
    # As above, a signed-in operator is never refused for making many requests.
    if grant_for_session(request.cookies.get(SESSION_COOKIE_NAME)) is None:
        _enforce_rate_limit(request)

    if auth_method(request) is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required: missing or invalid credentials.",
        )

    generation = revoke_all_sessions()
    broadcaster.close_revoked()
    clear_session_cookie(response, request)
    return {"authenticated": False, "sessions_revoked": True, "generation": generation}


@router.post("/auth/ws-ticket")
def create_ws_ticket(request: Request) -> dict:
    """Issue a short-lived, single-use ticket for the WebSocket handshake."""
    _require_configured_key()
    _enforce_rate_limit(request)

    # Prefer the session, as auth_method does, so the stream ends with it.
    grant = grant_for_session(request.cookies.get(SESSION_COOKIE_NAME))
    if grant is None and _header_key_is_valid(request.headers.get("X-NetWatch-Key")):
        grant = grant_for_key()
    if grant is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required: missing or invalid credentials.",
        )

    ticket, ttl = issue_ws_ticket(grant)
    return {"ticket": ticket, "expires_in": ttl}


__all__ = ["router"]
