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
from dataclasses import asdict, dataclass
from typing import Optional, Tuple
import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import secrets
import time

from fastapi import Header, HTTPException, status, Request
from fastapi.responses import JSONResponse
from starlette.requests import HTTPConnection

from backend.core.config import settings
from backend.core.state import state

logger = logging.getLogger("netwatch.security")

# Rate limit config: max requests per window
RATE_LIMIT_MAX = int(os.getenv("NETWATCH_RATE_LIMIT_MAX", "120"))
RATE_LIMIT_WINDOW_SECONDS = int(os.getenv("NETWATCH_RATE_LIMIT_WINDOW", "60"))

# Honors X-Forwarded-Proto for the Secure cookie flag. Client addresses are not
# affected: see ``_get_client_ip``.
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

# ─── Device cookie ───────────────────────────────────────────────────────────
# Marks a browser that has signed in before, so its failed sign-ins are counted
# separately from strangers on the same IP. It grants no access by itself.
DEVICE_COOKIE_NAME = "netwatch_device"
DEVICE_COOKIE_PATH = "/api/auth"
DEVICE_TTL_SECONDS = 180 * 24 * 3600

# An IPv6 host can pick any address in its /64, so the whole network is limited
# too. The allowance is larger because honest neighbours also share a /64.
IPV6_NETWORK_FACTOR = 5


def _get_client_ip(request: HTTPConnection) -> str:
    """The client's address, in one canonical form.

    Uvicorn has already resolved X-Forwarded-For, reading from the right and only
    through ``settings.TRUSTED_PROXIES``. Reading the header again here would let
    a client claim any address by sending its own entries first.
    """
    host = request.client.host if request.client else "unknown"
    try:
        address = ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return host
    return str(getattr(address, "ipv4_mapped", None) or address)


def ipv6_network(client_ip: str) -> Optional[str]:
    """The /64 a global or private IPv6 address belongs to, otherwise None."""
    try:
        address = ipaddress.ip_address(client_ip)
    except ValueError:
        return None
    if address.version != 6 or address.is_loopback:
        return None
    return str(ipaddress.ip_network((address, 64), strict=False))


def _check_rate_limit(client_ip: str) -> bool:
    """Sliding-window rate limiter. Returns True if the request is allowed."""
    if not state.rate_limit_allow(client_ip, RATE_LIMIT_MAX, RATE_LIMIT_WINDOW_SECONDS):
        return False
    # Charged second, so one host's refused requests do not drain the allowance
    # it shares with its neighbours.
    network = ipv6_network(client_ip)
    return network is None or state.rate_limit_allow(
        f"net:{network}", RATE_LIMIT_MAX * IPV6_NETWORK_FACTOR, RATE_LIMIT_WINDOW_SECONDS
    )


def check_rate_limit(client_ip: str) -> bool:
    """Public sliding-window rate limiter. Returns True if the request is allowed."""
    return _check_rate_limit(client_ip)


def request_within_rate_limit(request: Request) -> bool:
    """Rate limit a request by who sent it, falling back to its address.

    Signed-in and previously signed-in browsers get their own allowance, so a
    busy or hostile neighbour on the same IP cannot use it up. Both cookies are
    signed and only issued after a sign-in, so they cannot be made up.
    """
    grant = grant_for_session(request.cookies.get(SESSION_COOKIE_NAME))
    if grant is not None:
        identity = f"session:{grant.nonce}"
    else:
        device_id = known_device_id(request)
        if device_id is None:
            return _check_rate_limit(_get_client_ip(request))
        identity = f"device:{device_id}"
    return state.rate_limit_allow(identity, RATE_LIMIT_MAX, RATE_LIMIT_WINDOW_SECONDS)


# ─── Session tokens ──────────────────────────────────────────────────────────

def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _signing_key(purpose: str) -> bytes:
    """Derive a key per purpose, so one kind of token never verifies as another."""
    configured = settings.API_KEY.strip()
    return hashlib.sha256(f"netwatch-{purpose}-v1:{configured}".encode("utf-8")).digest()


def _encode_payload(payload: dict) -> str:
    return _b64encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )


def _sign(body: str, purpose: str) -> str:
    return _b64encode(
        hmac.new(_signing_key(purpose), body.encode("ascii"), hashlib.sha256).digest()
    )


def _verified_payload(token: Optional[str], purpose: str) -> Optional[dict]:
    """Return a token's payload if its structure and signature are valid."""
    # Cookies can carry any byte; our tokens are ASCII, and the comparison below
    # raises on anything else.
    if not token or not token.isascii() or not settings.API_KEY.strip():
        return None
    try:
        version, body, signature = token.split(".")
    except ValueError:
        return None
    if version != "v1" or not hmac.compare_digest(signature, _sign(body, purpose)):
        return None
    try:
        payload = json.loads(_b64decode(body).decode("utf-8"))
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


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
    token = f"v1.{body}.{_sign(body, 'session')}"
    # Register the nonce so logout / logout-all can revoke this exact session.
    state.register_session(nonce, SESSION_TTL_SECONDS)
    return token, SESSION_TTL_SECONDS


def _parse_verified_token(
    token: Optional[str], now: Optional[float] = None
) -> Optional[dict]:
    """Verify signature/structure/expiry and return the payload, or None."""
    payload = _verified_payload(token, "session")
    if payload is None:
        return None
    try:
        expires_at = int(payload["exp"])
        issued_at = int(payload["iat"])
    except (ValueError, KeyError, TypeError):
        return None

    current = now if now is not None else time.time()
    if current > expires_at:
        return None
    # Reject tokens issued implausibly far in the future (clock-skew tolerance).
    if issued_at > current + 60:
        return None
    return payload


@dataclass(frozen=True)
class AccessGrant:
    """What a live connection's access rests on, so it can be checked again later.

    A WebSocket is authorized once but stays open for hours. It keeps its grant
    and loses access when the grant stops being active.
    """

    generation: int
    # Set when access came from a browser session; None for the operator key.
    nonce: Optional[str] = None
    expires_at: Optional[float] = None

    def is_active(self, now: Optional[float] = None) -> bool:
        current = now if now is not None else time.time()
        if self.expires_at is not None and current > self.expires_at:
            return False
        # "Sign out everywhere" bumps the generation, which ends every grant.
        if self.generation != state.session_generation():
            return False
        return self.nonce is None or state.session_is_active(self.nonce)


def grant_for_session(
    token: Optional[str], now: Optional[float] = None
) -> Optional[AccessGrant]:
    """Return the grant behind a session token, or None if it gives no access."""
    payload = _parse_verified_token(token, now)
    if payload is None:
        return None

    nonce = payload.get("nonce")
    if not isinstance(nonce, str) or not nonce:
        return None
    try:
        generation = int(payload.get("gen", -1))
    except (TypeError, ValueError):
        return None

    grant = AccessGrant(generation=generation, nonce=nonce, expires_at=int(payload["exp"]))
    return grant if grant.is_active(now) else None


def grant_for_key() -> AccessGrant:
    """Grant for a caller whose operator key was just validated."""
    return AccessGrant(generation=state.session_generation())


def verify_session_token(token: Optional[str], now: Optional[float] = None) -> bool:
    """Validate signature, expiry, server-side nonce, and revocation generation."""
    return grant_for_session(token, now) is not None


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


# ─── Device cookie ───────────────────────────────────────────────────────────

def create_device_token(device_id: Optional[str] = None, now: Optional[float] = None) -> str:
    """Mint a signed device token, keeping ``device_id`` when renewing one."""
    issued_at = int(now if now is not None else time.time())
    body = _encode_payload(
        {"id": device_id or secrets.token_hex(16), "exp": issued_at + DEVICE_TTL_SECONDS}
    )
    return f"v1.{body}.{_sign(body, 'device')}"


def known_device_id(request: Request) -> Optional[str]:
    """Return the id of a browser that has signed in before, or None."""
    payload = _verified_payload(request.cookies.get(DEVICE_COOKIE_NAME), "device")
    if payload is None or time.time() > payload["exp"]:
        return None
    return payload["id"]


def set_device_cookie(response, device_id: Optional[str], request: Request) -> None:
    response.set_cookie(
        key=DEVICE_COOKIE_NAME,
        value=create_device_token(device_id),
        max_age=DEVICE_TTL_SECONDS,
        httponly=True,
        secure=_cookie_secure(request),
        samesite=_COOKIE_SAMESITE,
        path=DEVICE_COOKIE_PATH,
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

def issue_ws_ticket(grant: AccessGrant) -> Tuple[str, int]:
    """Mint a single-use, short-lived WebSocket ticket that carries ``grant``."""
    if not _configured_key():
        raise RuntimeError("Cannot issue a WebSocket ticket without NETWATCH_API_KEY configured.")
    ticket = secrets.token_urlsafe(32)
    state.issue_ticket(ticket, WS_TICKET_TTL_SECONDS, json.dumps(asdict(grant)))
    return ticket, WS_TICKET_TTL_SECONDS


def consume_ws_ticket(ticket: Optional[str]) -> Optional[AccessGrant]:
    """Consume a ticket exactly once. Expired/unknown tickets fail closed.

    A ticket is also refused when the session that requested it has ended.
    """
    stored = state.consume_ticket(ticket) if ticket else None
    if not stored:
        return None
    try:
        grant = AccessGrant(**json.loads(stored))
    except (TypeError, ValueError):
        return None
    return grant if grant.is_active() else None


def build_auth_denied_response(detail: str, status_code: int = status.HTTP_403_FORBIDDEN) -> JSONResponse:
    """Helper to build a JSON auth denial response (used by middleware)."""
    return JSONResponse(status_code=status_code, content={"detail": detail})
