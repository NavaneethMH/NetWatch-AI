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
- Repeated failed logins from one client IP trigger a temporary lockout.
- Sessions are tracked server-side by nonce, so logout revokes the exact session
  and ``POST /api/auth/logout-all`` invalidates every outstanding session.
- WebSocket clients obtain a short-lived, single-use ticket (or rely on the
  session cookie on same-origin handshakes). The operator key is never placed in
  a URL, so it cannot leak through proxy/access logs or browser history.
"""
from typing import Optional

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from backend.core.config import settings
from backend.core.security import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    _check_rate_limit,
    _get_client_ip,
    _header_key_is_valid,
    auth_method,
    clear_session_cookie,
    create_session_token,
    issue_ws_ticket,
    revoke_all_sessions,
    revoke_session_token,
    set_session_cookie,
)
from backend.core.state import state
from backend.core.totp import match_totp_step

router = APIRouter()

_RATE_LIMIT_HEADERS = {"Retry-After": "60"}
_GLOBAL_LOGIN_IDENTITY = "__global__"


class SessionLoginRequest(BaseModel):
    api_key: str = Field(min_length=1, max_length=512)
    # Optional when TOTP is not configured; required when it is.
    totp_code: Optional[str] = Field(default=None, max_length=16)


def _enforce_rate_limit(request: Request) -> None:
    if not _check_rate_limit(_get_client_ip(request)):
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


def _locked_retry_after(identity: str) -> int:
    """Return seconds until unlock, or 0 when not locked."""
    window = _lockout_window()
    max_attempts = int(settings.LOGIN_MAX_ATTEMPTS)
    if max_attempts > 0:
        count = state.login_failure_count(identity, window)
        if count >= max_attempts:
            return max(1, state.login_lockout_remaining(identity, window))

    global_max = int(settings.LOGIN_GLOBAL_MAX_ATTEMPTS)
    if global_max > 0:
        count = state.login_failure_count(_GLOBAL_LOGIN_IDENTITY, window)
        if count >= global_max:
            return max(1, state.login_lockout_remaining(_GLOBAL_LOGIN_IDENTITY, window))
    return 0


def _assert_not_locked(identity: str) -> None:
    retry_after = _locked_retry_after(identity)
    if retry_after > 0:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Try again later.",
            headers={"Retry-After": str(retry_after)},
        )


def _record_login_failure(identity: str) -> None:
    window = _lockout_window()
    if int(settings.LOGIN_MAX_ATTEMPTS) > 0:
        state.register_login_failure(identity, window)
    if int(settings.LOGIN_GLOBAL_MAX_ATTEMPTS) > 0:
        state.register_login_failure(_GLOBAL_LOGIN_IDENTITY, window)


def _clear_login_failures(identity: str) -> None:
    state.clear_login_failures(identity)
    state.clear_login_failures(_GLOBAL_LOGIN_IDENTITY)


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

    identity = _get_client_ip(request)
    _assert_not_locked(identity)

    if not _credentials_valid(payload.api_key, payload.totp_code):
        _record_login_failure(identity)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication failed: invalid operator key or one-time code.",
        )

    _clear_login_failures(identity)
    token, _ttl = create_session_token()
    set_session_cookie(response, token, request)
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
    """Revoke the presented session and clear the cookie.

    Always succeeds, even if already logged out, so a stale cookie cannot wedge
    the UI.
    """
    _enforce_rate_limit(request)
    revoke_session_token(request.cookies.get(SESSION_COOKIE_NAME))
    clear_session_cookie(response, request)
    return {"authenticated": False}


@router.post("/auth/logout-all")
def logout_all(request: Request, response: Response) -> dict:
    """Invalidate every outstanding session (all browsers/devices)."""
    _require_configured_key()
    _enforce_rate_limit(request)

    if auth_method(request) is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required: missing or invalid credentials.",
        )

    generation = revoke_all_sessions()
    clear_session_cookie(response, request)
    return {"authenticated": False, "sessions_revoked": True, "generation": generation}


@router.post("/auth/ws-ticket")
def create_ws_ticket(request: Request) -> dict:
    """Issue a short-lived, single-use ticket for the WebSocket handshake."""
    _require_configured_key()
    _enforce_rate_limit(request)

    if auth_method(request) is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required: missing or invalid credentials.",
        )

    ticket, ttl = issue_ws_ticket()
    return {"ticket": ticket, "expires_in": ttl}


__all__ = ["router"]
