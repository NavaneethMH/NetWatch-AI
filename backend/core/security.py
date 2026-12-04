# -*- coding: utf-8 -*-
"""Phase 13.1: Security & Operator Authorization Service.

Provides centralized API Key authorization for ALL endpoints.

Security Model:
1. **Fail-closed.** If NETWATCH_API_KEY is unset or empty, ALL operations are denied with 403 Forbidden
   in every environment (development included). There is no development bypass.
2. When NETWATCH_API_KEY is configured, a valid X-NetWatch-Key header is required for every request.
3. Secrets are compared using hmac.compare_digest to prevent timing attacks.
4. Secrets are NEVER logged.
5. Simple in-memory sliding-window rate limiting protects read endpoints from abuse.
"""
from typing import Optional
import hmac
import logging
import time
from collections import defaultdict
from fastapi import Header, HTTPException, status, Request
from fastapi.responses import JSONResponse
from backend.core.config import settings

logger = logging.getLogger("netwatch.security")

# In-memory sliding-window rate limiter: {client_ip: [timestamps]}
_RATE_LIMIT_STORE: dict[str, list[float]] = defaultdict(list)

# Rate limit config: max requests per window
RATE_LIMIT_MAX = int(__import__("os").getenv("NETWATCH_RATE_LIMIT_MAX", "120"))
RATE_LIMIT_WINDOW_SECONDS = int(__import__("os").getenv("NETWATCH_RATE_LIMIT_WINDOW", "60"))

# Only trust proxy headers when explicitly enabled. Otherwise a client can spoof
# X-Forwarded-For to bypass rate limiting by rotating fake IPs.
_TRUST_PROXY_HEADERS = __import__("os").getenv("NETWATCH_TRUST_PROXY", "").lower() in {"1", "true", "yes"}

# Hard cap on tracked client IPs to bound memory under a distributed/spoofed flood.
_RATE_LIMIT_MAX_CLIENTS = 10_000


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


def _validate_key(
    x_netwatch_key: Optional[str],
    operation: str = "api access",
) -> bool:
    """Core key validation. Fail-closed: no configured key means deny all."""
    configured_key = settings.API_KEY.strip()

    # Fail-closed: if no key is configured, deny everything in every environment
    if not configured_key:
        logger.error(f"{operation} rejected: NETWATCH_API_KEY is not configured.")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: server authorization key is not configured.",
        )

    if not x_netwatch_key:
        logger.warning(f"{operation} rejected: missing X-NetWatch-Key header.")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required: missing X-NetWatch-Key header.",
        )

    if not hmac.compare_digest(x_netwatch_key.strip(), configured_key):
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
    Fail-closed if NETWATCH_API_KEY is not configured. Includes rate limiting.
    """
    client_ip = _get_client_ip(request)
    if not _check_rate_limit(client_ip):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded. Try again later.",
            headers={"Retry-After": str(RATE_LIMIT_WINDOW_SECONDS)},
        )
    return _validate_key(x_netwatch_key, "read access")


def require_operator_auth(
    x_netwatch_key: Optional[str] = Header(None, alias="X-NetWatch-Key"),
) -> bool:
    """FastAPI dependency to authorize sensitive operator actions.
    Fail-closed if NETWATCH_API_KEY is not configured.
    """
    return _validate_key(x_netwatch_key, "operator action")


def build_auth_denied_response(detail: str, status_code: int = status.HTTP_403_FORBIDDEN) -> JSONResponse:
    """Helper to build a JSON auth denial response (used by middleware)."""
    return JSONResponse(status_code=status_code, content={"detail": detail})
