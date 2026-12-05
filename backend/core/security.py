# -*- coding: utf-8 -*-
"""Phase 13.1: Security & Operator Authorization Service.

Provides centralized API authorization for ALL endpoints.

Security Model:
1. **Fail-closed.** If NETWATCH_API_KEY is unset or empty, ALL operations are denied
   with 403 Forbidden in every environment (development included). There is no
   development bypass.
2. Two credential forms are accepted:
   - `X-NetWatch-Key: <key>` for non-browser clients and automation.
   - An HttpOnly, SameSite session cookie minted by `POST /api/auth/session`.
     The browser never stores the raw key; it exchanges it once for a signed,
     expiring session token.
3. WebSocket clients present the session cookie automatically, or a single-use,
   short-lived ticket obtained from `POST /api/auth/ws-ticket`. The long-lived
   operator key is never placed in a URL.
4. Session tokens are HMAC-SHA256 signed with a key derived from NETWATCH_API_KEY,
   so rotating the operator key invalidates every outstanding session. Each token
   also carries a random nonce registered server-side, which makes individual
   logout and "log out everywhere" revocations effective immediately.
5. Secrets are compared using hmac.compare_digest to prevent timing attacks.
6. Secrets are NEVER logged.
7. Sliding-window rate limiting protects endpoints from abuse. Rate-limit
   buckets, WebSocket tickets, session nonces, and login lockout counters live in
   the shared state backend (``backend.core.state``): in-process by default, or
   Redis when ``NETWATCH_REDIS_URL`` is configured.
"""
from typing import Optional, Tuple
import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time

from fastapi import Header, HTTPException, status, Request
from fastapi.responses import JSONResponse

from backend.core.config import settings
from backend.core.state import state

logger = logging.getLogger("netwatch.security")

# Rate limit config: max requests per window
RATE_LIMIT_MAX = int(os.getenv("NETWATCH_RATE_LIMIT_MAX", "120"))
RATE_LIMIT_WINDOW_SECONDS = int(os.getenv("NETWATCH_RATE_LIMIT_WINDOW", "60"))

# Only trust proxy headers when explicitly enabled. Otherwise a client can spoof
# X-Forwarded-For to bypass rate limiting by rotating fake IPs.
_TRUST_PROXY_HEADERS = os.getenv("NETWATCH_TRUST_PROXY", "").lower() in {"1", "true", "yes"}

# ─── Session cookie configuration ────────────────────────────────────────────
SESSION_COOKIE_NAME = "netwatch_session"
SESSION_TTL_SECONDS = int(os.getenv("NETWATCH_SESSION_TTL", "28800"))  # 8 hours
_COOKIE_SECURE_ENV = os.getenv("NETWATCH_COOKIE_SECURE", "").strip().lower()
_COOKIE_SAMESITE = os.getenv("NETWATCH_COOKIE_SAMESITE", "strict").strip().lower()
if _COOKIE_SAMESITE not in {"strict", "lax", "none"}:
    _COOKIE_SAMESITE = "strict"

# ─── Single-use WebSocket tickets ────────────────────────────────────────────
WS_TICKET_TTL_SECONDS = int(os.getenv("NETWATCH_WS_TICKET_TTL", "30"))


def _get_client_ip(request: Request) -> str:
    """Best-effort client IP extraction.

    Proxy headers are only honored when NETWATCH_TRUST_PROXY is enabled, because
    trusting them unconditionally lets clients spoof their IP and evade limits.
    """
    if _TRUST_PROXY_HEADERS:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()
        real_ip = request.headers.get("x-real-ip")
        if real_ip:
            return real_ip
    client = request.client
    return client.host if client else "unknown"


def _check_rate_limit(client_ip: str) -> bool:
    """Sliding-window rate limiter. Returns True if the request is allowed."""
    return state.rate_limit_allow(client_ip, RATE_LIMIT_MAX, RATE_LIMIT_WINDOW_SECONDS)


def check_rate_limit(client_ip: str) -> bool:
    """Public sliding-window rate limiter. Returns True if the request is allowed."""
    return _check_rate_limit(client_ip)


# ─── Session tokens ──────────────────────────────────────────────────────────

def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _session_signing_key() -> bytes:
    """Derive a dedicated signing key so the raw operator key is never reused."""
    configured = settings.API_KEY.strip()
    return hashlib.sha256(f"netwatch-session-v1:{configured}".encode("utf-8")).digest()


def _encode_payload(payload: dict) -> str:
    return _b64encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )


def _sign(body: str) -> str:
    return _b64encode(
        hmac.new(_session_signing_key(), body.encode("ascii"), hashlib.sha256).digest()
    )


def create_session_token(now: Optional[float] = None) -> Tuple[str, int]:
    """Mint a signed, expiring session token. Raises if no key is configured."""
    if not settings.API_KEY.strip():
        raise RuntimeError("Cannot mint a session without NETWATCH_API_KEY configured.")
    issued_at = int(now if now is not None else time.time())
    nonce = secrets.token_hex(16)
    payload = {
        "iat": issued_at,
        "exp": issued_at + SESSION_TTL_SECONDS,
        "nonce": nonce,
        "gen": state.session_generation(),
    }
    body = _encode_payload(payload)
    token = f"v1.{body}.{_sign(body)}"
    # Register the nonce so logout / logout-all can revoke this exact session.
    state.register_session(nonce, SESSION_TTL_SECONDS)
    return token, SESSION_TTL_SECONDS


def _parse_verified_token(
    token: Optional[str], now: Optional[float] = None
) -> Optional[dict]:
    """Verify signature/structure/expiry and return the payload, or None."""
    if not token or not settings.API_KEY.strip():
        return None
    try:
        version, body, signature = token.split(".")
    except ValueError:
        return None
    if version != "v1":
        return None

    if not hmac.compare_digest(signature, _sign(body)):
        return None

    try:
        payload = json.loads(_b64decode(body).decode("utf-8"))
        expires_at = int(payload["exp"])
        issued_at = int(payload["iat"])
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        return None

    current = now if now is not None else time.time()
    if current > expires_at:
        return None
    # Reject tokens issued implausibly far in the future (clock-skew tolerance).
    if issued_at > current + 60:
        return None
    return payload


def verify_session_token(token: Optional[str], now: Optional[float] = None) -> bool:
    """Validate signature, expiry, server-side nonce, and revocation generation."""
    payload = _parse_verified_token(token, now)
    if payload is None:
        return False

    nonce = payload.get("nonce")
    if not isinstance(nonce, str) or not nonce:
        return False

    try:
        generation = int(payload.get("gen", -1))
    except (TypeError, ValueError):
        return False
    if generation != state.session_generation():
        return False

    return state.session_is_active(nonce)


def revoke_session_token(token: Optional[str]) -> bool:
    """Revoke a single session token (best effort, signature verified first)."""
    payload = _parse_verified_token(token)
    if payload is None:
        return False
    nonce = payload.get("nonce")
    if not isinstance(nonce, str) or not nonce:
        return False
    state.revoke_session(nonce)
    return True


def revoke_all_sessions() -> int:
    """Invalidate every outstanding session by bumping the revocation generation."""
    return state.revoke_all_sessions()


def _cookie_secure(request: Request) -> bool:
    """Decide the Secure cookie flag.

    Explicit env override wins. Otherwise auto-detect HTTPS, including a trusted
    reverse proxy that terminates TLS.
    """
    if _COOKIE_SECURE_ENV in {"1", "true", "yes", "on"}:
        return True
    if _COOKIE_SECURE_ENV in {"0", "false", "no", "off"}:
        return False
    if request.url.scheme == "https":
        return True
    if _TRUST_PROXY_HEADERS:
        forwarded_proto = request.headers.get("x-forwarded-proto", "")
        if forwarded_proto.split(",")[0].strip().lower() == "https":
            return True
    return False


def set_session_cookie(response, token: str, request: Request) -> None:
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        secure=_cookie_secure(request),
        samesite=_COOKIE_SAMESITE,
        path="/",
    )


def clear_session_cookie(response, request: Request) -> None:
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        secure=_cookie_secure(request),
        samesite=_COOKIE_SAMESITE,
    )


# ─── Credential validation ───────────────────────────────────────────────────

def _configured_key() -> str:
    return settings.API_KEY.strip()


def _accepted_keys() -> list[str]:
    """Current operator key plus any rotation-grace keys."""
    keys = []
    current = _configured_key()
    if current:
        keys.append(current)
    for previous in getattr(settings, "API_KEY_PREVIOUS", []) or []:
        candidate = previous.strip() if isinstance(previous, str) else ""
        if candidate and candidate not in keys:
            keys.append(candidate)
    return keys


def _header_key_is_valid(provided_key: Optional[str]) -> bool:
    if not provided_key:
        return False
    try:
        provided = provided_key.strip().encode("utf-8")
    except (TypeError, ValueError):
        return False
    valid = False
    for configured in _accepted_keys():
        try:
            if hmac.compare_digest(provided, configured.encode("utf-8")):
                valid = True
        except (TypeError, ValueError):
            continue
    return valid


def validate_header_key(provided_key: Optional[str]) -> bool:
    """Public wrapper for constant-time operator-key validation."""
    return _header_key_is_valid(provided_key)


def _has_valid_session_cookie(request: Request) -> bool:
    return verify_session_token(request.cookies.get(SESSION_COOKIE_NAME))


def auth_method(request: Request, header_key: Optional[str] = None) -> Optional[str]:
    """Return the credential type used, or None when unauthenticated.

    Cookie auth is preferred; a valid header key is also accepted. Returns None
    when no operator key is configured (fail-closed).
    """
    if not _configured_key():
        return None
    if _has_valid_session_cookie(request):
        return "cookie"
    candidate = header_key if header_key is not None else request.headers.get("X-NetWatch-Key")
    if _header_key_is_valid(candidate):
        return "header"
    return None


def request_is_authenticated(request: Request, header_key: Optional[str] = None) -> bool:
    return auth_method(request, header_key) is not None


def _validate_key(
    x_netwatch_key: Optional[str],
    operation: str = "api access",
) -> bool:
    """Core key validation. Fail-closed: no configured key means deny all."""
    configured_key = _configured_key()

    # Fail-closed: if no key is configured, deny everything in every environment
    if not configured_key:
        logger.error(f"{operation} rejected: NETWATCH_API_KEY is not configured.")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: server authorization key is not configured.",
        )

    if not x_netwatch_key:
        logger.warning(f"{operation} rejected: missing credentials.")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required: missing credentials.",
        )

    if not _header_key_is_valid(x_netwatch_key):
        logger.warning(f"{operation} rejected: invalid X-NetWatch-Key.")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication failed: invalid X-NetWatch-Key.",
        )
    return True


def require_auth(
    request: Request,
    x_netwatch_key: Optional[str] = Header(None, alias="X-NetWatch-Key"),
) -> bool:
    """FastAPI dependency to require authentication for read endpoints.
    Fail-closed if NETWATCH_API_KEY is not configured.
    Accepts either a session cookie or the X-NetWatch-Key header.
    Rate limiting is applied once, globally, by the auth middleware.
    """
    if not _configured_key():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: server authorization key is not configured.",
        )

    if request_is_authenticated(request, x_netwatch_key):
        return True

    if not x_netwatch_key and not request.cookies.get(SESSION_COOKIE_NAME):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required: missing credentials.",
        )
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication failed: invalid or expired credentials.",
    )


def require_operator_auth(
    request: Request,
    x_netwatch_key: Optional[str] = Header(None, alias="X-NetWatch-Key"),
) -> bool:
    """FastAPI dependency to authorize sensitive operator actions.
    Fail-closed if NETWATCH_API_KEY is not configured.
    Accepts either a session cookie or the X-NetWatch-Key header.
    """
    if not _configured_key():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: server authorization key is not configured.",
        )

    if request_is_authenticated(request, x_netwatch_key):
        return True

    if not x_netwatch_key and not request.cookies.get(SESSION_COOKIE_NAME):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required: missing credentials.",
        )
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication failed: invalid or expired credentials.",
    )


# ─── Browser origin checks ───────────────────────────────────────────────────

def origin_is_allowed(origin: Optional[str]) -> bool:
    """Return True when ``origin`` exactly matches a configured CORS origin.

    Used for WebSocket handshakes, which browsers send cross-site without any
    CORS enforcement. Callers decide how to treat a missing Origin header.
    """
    if not origin:
        return False
    normalized = origin.strip().rstrip("/")
    return any(normalized == allowed.rstrip("/") for allowed in settings.CORS_ORIGINS)


# ─── WebSocket tickets ───────────────────────────────────────────────────────

def issue_ws_ticket() -> Tuple[str, int]:
    """Mint a single-use, short-lived WebSocket ticket."""
    if not _configured_key():
        raise RuntimeError("Cannot issue a WebSocket ticket without NETWATCH_API_KEY configured.")
    ticket = secrets.token_urlsafe(32)
    state.issue_ticket(ticket, WS_TICKET_TTL_SECONDS)
    return ticket, WS_TICKET_TTL_SECONDS


def consume_ws_ticket(ticket: Optional[str]) -> bool:
    """Consume a ticket exactly once. Expired/unknown tickets fail closed."""
    if not ticket:
        return False
    return state.consume_ticket(ticket)


def build_auth_denied_response(detail: str, status_code: int = status.HTTP_403_FORBIDDEN) -> JSONResponse:
    """Helper to build a JSON auth denial response (used by middleware)."""
    return JSONResponse(status_code=status_code, content={"detail": detail})
