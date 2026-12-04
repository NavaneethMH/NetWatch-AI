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
   so rotating the operator key invalidates every outstanding session.
5. Secrets are compared using hmac.compare_digest to prevent timing attacks.
6. Secrets are NEVER logged.
7. Simple in-memory sliding-window rate limiting protects endpoints from abuse.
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
from collections import defaultdict

from fastapi import Header, HTTPException, status, Request
from fastapi.responses import JSONResponse

from backend.core.config import settings

logger = logging.getLogger("netwatch.security")

# In-memory sliding-window rate limiter: {client_ip: [timestamps]}
_RATE_LIMIT_STORE: dict[str, list[float]] = defaultdict(list)

# Rate limit config: max requests per window
RATE_LIMIT_MAX = int(os.getenv("NETWATCH_RATE_LIMIT_MAX", "120"))
RATE_LIMIT_WINDOW_SECONDS = int(os.getenv("NETWATCH_RATE_LIMIT_WINDOW", "60"))

# Only trust proxy headers when explicitly enabled. Otherwise a client can spoof
# X-Forwarded-For to bypass rate limiting by rotating fake IPs.
_TRUST_PROXY_HEADERS = os.getenv("NETWATCH_TRUST_PROXY", "").lower() in {"1", "true", "yes"}

# Hard cap on tracked client IPs to bound memory under a distributed/spoofed flood.
_RATE_LIMIT_MAX_CLIENTS = 10_000

# ─── Session cookie configuration ────────────────────────────────────────────
SESSION_COOKIE_NAME = "netwatch_session"
SESSION_TTL_SECONDS = int(os.getenv("NETWATCH_SESSION_TTL", "28800"))  # 8 hours
_COOKIE_SECURE_ENV = os.getenv("NETWATCH_COOKIE_SECURE", "").strip().lower()
_COOKIE_SAMESITE = os.getenv("NETWATCH_COOKIE_SAMESITE", "strict").strip().lower()
if _COOKIE_SAMESITE not in {"strict", "lax", "none"}:
    _COOKIE_SAMESITE = "strict"

# ─── Single-use WebSocket tickets ────────────────────────────────────────────
WS_TICKET_TTL_SECONDS = int(os.getenv("NETWATCH_WS_TICKET_TTL", "30"))
_WS_TICKET_MAX = 5_000
_WS_TICKETS: dict[str, float] = {}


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


def _prune_rate_limit_store(now: float) -> None:
    """Drop expired buckets and bound total tracked clients."""
    window_start = now - RATE_LIMIT_WINDOW_SECONDS
    if len(_RATE_LIMIT_STORE) > _RATE_LIMIT_MAX_CLIENTS:
        # Evict buckets with no activity inside the current window first.
        stale = [ip for ip, ts in _RATE_LIMIT_STORE.items() if not ts or ts[-1] <= window_start]
        for ip in stale:
            _RATE_LIMIT_STORE.pop(ip, None)
        # If still over the cap, drop oldest-activity buckets deterministically.
        if len(_RATE_LIMIT_STORE) > _RATE_LIMIT_MAX_CLIENTS:
            for ip, _ in sorted(_RATE_LIMIT_STORE.items(), key=lambda kv: kv[1][-1] if kv[1] else 0.0)[
                : len(_RATE_LIMIT_STORE) - _RATE_LIMIT_MAX_CLIENTS
            ]:
                _RATE_LIMIT_STORE.pop(ip, None)


def _check_rate_limit(client_ip: str) -> bool:
    """Sliding-window rate limiter implementation. Returns True if the request is allowed."""
    now = time.time()
    _prune_rate_limit_store(now)
    window_start = now - RATE_LIMIT_WINDOW_SECONDS
    timestamps = _RATE_LIMIT_STORE[client_ip]
    # Prune expired entries
    _RATE_LIMIT_STORE[client_ip] = [t for t in timestamps if t > window_start]
    if len(_RATE_LIMIT_STORE[client_ip]) >= RATE_LIMIT_MAX:
        return False
    _RATE_LIMIT_STORE[client_ip].append(now)
    return True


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


def create_session_token(now: Optional[float] = None) -> Tuple[str, int]:
    """Mint a signed, expiring session token. Raises if no key is configured."""
    if not settings.API_KEY.strip():
        raise RuntimeError("Cannot mint a session without NETWATCH_API_KEY configured.")
    issued_at = int(now if now is not None else time.time())
    payload = {
        "iat": issued_at,
        "exp": issued_at + SESSION_TTL_SECONDS,
        "nonce": secrets.token_hex(16),
    }
    body = _b64encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signature = _b64encode(
        hmac.new(_session_signing_key(), body.encode("ascii"), hashlib.sha256).digest()
    )
    return f"v1.{body}.{signature}", SESSION_TTL_SECONDS


def verify_session_token(token: Optional[str], now: Optional[float] = None) -> bool:
    """Validate signature, structure, and expiry of a session token."""
    if not token or not settings.API_KEY.strip():
        return False
    try:
        version, body, signature = token.split(".")
    except ValueError:
        return False
    if version != "v1":
        return False

    expected = _b64encode(
        hmac.new(_session_signing_key(), body.encode("ascii"), hashlib.sha256).digest()
    )
    if not hmac.compare_digest(signature, expected):
        return False

    try:
        payload = json.loads(_b64decode(body).decode("utf-8"))
        expires_at = int(payload["exp"])
        issued_at = int(payload["iat"])
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        return False

    current = now if now is not None else time.time()
    if current > expires_at:
        return False
    # Reject tokens issued implausibly far in the future (clock-skew tolerance).
    if issued_at > current + 60:
        return False
    return True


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


def _header_key_is_valid(provided_key: Optional[str]) -> bool:
    configured = _configured_key()
    if not configured or not provided_key:
        return False
    try:
        return hmac.compare_digest(provided_key.strip().encode("utf-8"), configured.encode("utf-8"))
    except (TypeError, ValueError):
        return False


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


# ─── WebSocket tickets ───────────────────────────────────────────────────────

def _prune_ws_tickets(now: float) -> None:
    expired = [ticket for ticket, expires_at in _WS_TICKETS.items() if expires_at <= now]
    for ticket in expired:
        _WS_TICKETS.pop(ticket, None)
    if len(_WS_TICKETS) > _WS_TICKET_MAX:
        overflow = len(_WS_TICKETS) - _WS_TICKET_MAX
        for ticket, _ in sorted(_WS_TICKETS.items(), key=lambda kv: kv[1])[:overflow]:
            _WS_TICKETS.pop(ticket, None)


def issue_ws_ticket() -> Tuple[str, int]:
    """Mint a single-use, short-lived WebSocket ticket."""
    if not _configured_key():
        raise RuntimeError("Cannot issue a WebSocket ticket without NETWATCH_API_KEY configured.")
    now = time.time()
    _prune_ws_tickets(now)
    ticket = secrets.token_urlsafe(32)
    _WS_TICKETS[ticket] = now + WS_TICKET_TTL_SECONDS
    return ticket, WS_TICKET_TTL_SECONDS


def consume_ws_ticket(ticket: Optional[str]) -> bool:
    """Consume a ticket exactly once. Expired/unknown tickets fail closed."""
    if not ticket:
        return False
    now = time.time()
    _prune_ws_tickets(now)
    expires_at = _WS_TICKETS.pop(ticket, None)
    return bool(expires_at is not None and now <= expires_at)


def build_auth_denied_response(detail: str, status_code: int = status.HTTP_403_FORBIDDEN) -> JSONResponse:
    """Helper to build a JSON auth denial response (used by middleware)."""
    return JSONResponse(status_code=status_code, content={"detail": detail})
