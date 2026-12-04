# -*- coding: utf-8 -*-
"""Session and WebSocket-ticket authentication endpoints.

These routes are intentionally exempt from the global auth middleware so that
an unauthenticated browser can reach the login endpoint. Each route performs its
own authorization and rate limiting.

Security model:
- The operator key is exchanged once for a signed, HttpOnly session cookie. The
  browser never persists the raw key and JavaScript cannot read the cookie.
- WebSocket clients obtain a short-lived, single-use ticket (or rely on the
  session cookie on same-origin handshakes). The operator key is never placed in
  a URL, so it cannot leak through proxy/access logs or browser history.
"""
from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from backend.core.config import settings
from backend.core.security import (
    SESSION_TTL_SECONDS,
    _check_rate_limit,
    _get_client_ip,
    _header_key_is_valid,
    auth_method,
    clear_session_cookie,
    create_session_token,
    issue_ws_ticket,
    set_session_cookie,
)

router = APIRouter()

_RATE_LIMIT_HEADERS = {"Retry-After": "60"}


class SessionLoginRequest(BaseModel):
    api_key: str = Field(min_length=1, max_length=512)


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
    }


@router.post("/auth/session")
def create_session(
    payload: SessionLoginRequest,
    request: Request,
    response: Response,
) -> dict:
    """Validate the operator key and mint an HttpOnly session cookie."""
    _require_configured_key()
    _enforce_rate_limit(request)

    if not _header_key_is_valid(payload.api_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication failed: invalid operator key.",
        )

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
    """Clear the session cookie (logout). Always succeeds, even if already out."""
    _enforce_rate_limit(request)
    clear_session_cookie(response, request)
    return {"authenticated": False}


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
