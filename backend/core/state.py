# -*- coding: utf-8 -*-
"""Shared state backend for NetWatch AI.

NetWatch keeps four kinds of short-lived security state:

* sliding-window rate-limit buckets,
* single-use WebSocket tickets,
* session nonces + a revocation generation counter,
* login-failure counters for lockout,
* recently accepted TOTP time steps (one-time-code replay protection).

By default this state lives in-process. That is correct for the supported
single-worker deployment, but a multi-process or multi-instance deployment needs
shared state so that a ticket minted by one worker is consumable by another and
a logout on one worker invalidates the session everywhere.

Set ``NETWATCH_REDIS_URL`` (for example ``redis://127.0.0.1:6379/0``) to use
Redis. If Redis is configured but unreachable, NetWatch logs a warning and falls
back to in-memory state rather than failing closed for the whole app; the
fallback is explicitly single-process only.
"""
from __future__ import annotations

import logging
import secrets
import threading
import time
from typing import Optional

from backend.core.config import settings

logger = logging.getLogger("netwatch.state")

_RATE_LIMIT_MAX_CLIENTS = 10_000
_TICKET_MAX = 5_000
_SESSION_MAX = 10_000
_LOGIN_IDENTITY_MAX = 10_000


def _prune_oldest(mapping: dict, limit: int, key) -> None:
    """Drop the oldest entries until ``mapping`` is within ``limit``."""
    overflow = len(mapping) - limit
    if overflow <= 0:
        return
    for victim, _ in sorted(mapping.items(), key=lambda kv: key(kv[1]))[:overflow]:
        mapping.pop(victim, None)


class InMemoryState:
    """Process-local implementation. Safe only with a single worker."""

    is_shared = False

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._rate: dict[str, list[float]] = {}
        self._tickets: dict[str, tuple[float, str]] = {}
        self._sessions: dict[str, float] = {}
        self._login_failures: dict[str, list[float]] = {}
        self._totp_steps: dict[int, float] = {}
        self._session_generation = 0

    # ── rate limiting ────────────────────────────────────────────────────────
    def rate_limit_allow(self, client_ip: str, max_requests: int, window_seconds: int) -> bool:
        now = time.time()
        window_start = now - window_seconds
        with self._lock:
            if len(self._rate) > _RATE_LIMIT_MAX_CLIENTS:
                stale = [ip for ip, ts in self._rate.items() if not ts or ts[-1] <= window_start]
                for ip in stale:
                    self._rate.pop(ip, None)
                _prune_oldest(self._rate, _RATE_LIMIT_MAX_CLIENTS, lambda ts: ts[-1] if ts else 0.0)

            bucket = [t for t in self._rate.get(client_ip, []) if t > window_start]
            if len(bucket) >= max_requests:
                self._rate[client_ip] = bucket
                return False
            bucket.append(now)
            self._rate[client_ip] = bucket
            return True

    # ── WebSocket tickets ────────────────────────────────────────────────────
    def issue_ticket(self, ticket: str, ttl_seconds: int, grant: str) -> None:
        """Store a ticket with the serialized grant its holder will receive."""
        now = time.time()
        with self._lock:
            expired = [t for t, (exp, _) in self._tickets.items() if exp <= now]
            for t in expired:
                self._tickets.pop(t, None)
            _prune_oldest(self._tickets, _TICKET_MAX, lambda entry: entry[0])
            self._tickets[ticket] = (now + ttl_seconds, grant)

    def consume_ticket(self, ticket: str) -> Optional[str]:
        """Return the ticket's grant once, or None if unknown, used, or expired."""
        now = time.time()
        with self._lock:
            expires_at, grant = self._tickets.pop(ticket, (0.0, None))
            return grant if now <= expires_at else None

    # ── session revocation ───────────────────────────────────────────────────
    def register_session(self, nonce: str, ttl_seconds: int) -> None:
        now = time.time()
        with self._lock:
            expired = [n for n, exp in self._sessions.items() if exp <= now]
            for n in expired:
                self._sessions.pop(n, None)
            _prune_oldest(self._sessions, _SESSION_MAX, lambda exp: exp)
            self._sessions[nonce] = now + ttl_seconds

    def session_is_active(self, nonce: str) -> bool:
        if not nonce:
            return False
        now = time.time()
        with self._lock:
            expires_at = self._sessions.get(nonce)
            if expires_at is None:
                return False
            if expires_at <= now:
                self._sessions.pop(nonce, None)
                return False
            return True

    def revoke_session(self, nonce: str) -> None:
        with self._lock:
            self._sessions.pop(nonce, None)

    def revoke_all_sessions(self) -> int:
        with self._lock:
            self._sessions.clear()
            self._session_generation += 1
            return self._session_generation

    def session_generation(self) -> int:
        with self._lock:
            return self._session_generation

    # ── TOTP replay protection ───────────────────────────────────────────────
    def claim_totp_step(self, step: int, ttl_seconds: int) -> bool:
        """Atomically mark a TOTP time step as used. False if already used."""
        now = time.time()
        with self._lock:
            for s, exp in list(self._totp_steps.items()):
                if exp <= now:
                    self._totp_steps.pop(s, None)
            if step in self._totp_steps:
                return False
            self._totp_steps[step] = now + ttl_seconds
            return True

    # ── login lockout ────────────────────────────────────────────────────────
    def register_login_failure(self, identity: str, window_seconds: int) -> int:
        now = time.time()
        window_start = now - window_seconds
        with self._lock:
            if len(self._login_failures) > _LOGIN_IDENTITY_MAX:
                stale = [
                    ident
                    for ident, ts in self._login_failures.items()
                    if not ts or ts[-1] <= window_start
                ]
                for ident in stale:
                    self._login_failures.pop(ident, None)
                _prune_oldest(
                    self._login_failures,
                    _LOGIN_IDENTITY_MAX,
                    lambda ts: ts[-1] if ts else 0.0,
                )
            bucket = [t for t in self._login_failures.get(identity, []) if t > window_start]
            bucket.append(now)
            self._login_failures[identity] = bucket
            return len(bucket)

    def login_failure_count(self, identity: str, window_seconds: int) -> int:
        now = time.time()
        window_start = now - window_seconds
        with self._lock:
            bucket = [t for t in self._login_failures.get(identity, []) if t > window_start]
            if bucket:
                self._login_failures[identity] = bucket
            else:
                self._login_failures.pop(identity, None)
            return len(bucket)

    def login_lockout_remaining(self, identity: str, window_seconds: int) -> int:
        now = time.time()
        window_start = now - window_seconds
        with self._lock:
            bucket = [t for t in self._login_failures.get(identity, []) if t > window_start]
            if not bucket:
                return 0
            return max(0, int(bucket[0] + window_seconds - now) + 1)

    def clear_login_failures(self, identity: str) -> None:
        with self._lock:
            self._login_failures.pop(identity, None)

    # ── tests ────────────────────────────────────────────────────────────────
    def reset(self) -> None:
        with self._lock:
            self._rate.clear()
            self._tickets.clear()
            self._sessions.clear()
            self._login_failures.clear()
            self._totp_steps.clear()
            self._session_generation = 0


_RATE_LIMIT_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]
redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
local count = redis.call('ZCARD', key)
if count >= limit then
  return 0
end
redis.call('ZADD', key, now, member)
redis.call('PEXPIRE', key, math.ceil(window * 1000))
return 1
"""


class RedisState:
    """Redis-backed implementation for multi-process / multi-instance deployments."""

    is_shared = True

    def __init__(self, client) -> None:
        self._r = client
        self._rate_script = client.register_script(_RATE_LIMIT_LUA)

    # ── rate limiting ────────────────────────────────────────────────────────
    def rate_limit_allow(self, client_ip: str, max_requests: int, window_seconds: int) -> bool:
        member = f"{time.time_ns()}:{secrets.token_hex(4)}"
        allowed = self._rate_script(
            keys=[f"nw:rl:{client_ip}"],
            args=[time.time(), window_seconds, max_requests, member],
        )
        return bool(allowed)

    # ── WebSocket tickets ────────────────────────────────────────────────────
    def issue_ticket(self, ticket: str, ttl_seconds: int, grant: str) -> None:
        self._r.set(f"nw:ticket:{ticket}", grant, ex=max(1, int(ttl_seconds)))

    def consume_ticket(self, ticket: str) -> Optional[str]:
        key = f"nw:ticket:{ticket}"
        try:
            return self._r.getdel(key)
        except AttributeError:  # redis-py < 4.0
            pipe = self._r.pipeline()
            pipe.get(key)
            pipe.delete(key)
            value, _ = pipe.execute()
            return value

    # ── session revocation ───────────────────────────────────────────────────
    def register_session(self, nonce: str, ttl_seconds: int) -> None:
        self._r.set(f"nw:sess:{nonce}", "1", ex=max(1, int(ttl_seconds)))

    def session_is_active(self, nonce: str) -> bool:
        return bool(nonce) and bool(self._r.exists(f"nw:sess:{nonce}"))

    def revoke_session(self, nonce: str) -> None:
        if nonce:
            self._r.delete(f"nw:sess:{nonce}")

    def revoke_all_sessions(self) -> int:
        return int(self._r.incr("nw:sessgen"))

    def session_generation(self) -> int:
        value = self._r.get("nw:sessgen")
        return int(value) if value else 0

    # ── TOTP replay protection ───────────────────────────────────────────────
    def claim_totp_step(self, step: int, ttl_seconds: int) -> bool:
        """Atomically mark a TOTP time step as used (SET NX). False if reused."""
        return bool(
            self._r.set(f"nw:totp:{int(step)}", "1", nx=True, ex=max(1, int(ttl_seconds)))
        )

    # ── login lockout ────────────────────────────────────────────────────────
    def register_login_failure(self, identity: str, window_seconds: int) -> int:
        key = f"nw:lf:{identity}"
        pipe = self._r.pipeline()
        pipe.incr(key)
        pipe.expire(key, max(1, int(window_seconds)))
        count, _ = pipe.execute()
        return int(count)

    def login_failure_count(self, identity: str, window_seconds: int) -> int:
        value = self._r.get(f"nw:lf:{identity}")
        return int(value) if value else 0

    def login_lockout_remaining(self, identity: str, window_seconds: int) -> int:
        ttl = self._r.ttl(f"nw:lf:{identity}")
        return max(0, int(ttl)) if ttl and ttl > 0 else 0

    def clear_login_failures(self, identity: str) -> None:
        self._r.delete(f"nw:lf:{identity}")

    # ── tests ────────────────────────────────────────────────────────────────
    def reset(self) -> None:
        for key in self._r.scan_iter(match="nw:*"):
            self._r.delete(key)


def _build_state():
    url = getattr(settings, "REDIS_URL", "").strip()
    if not url:
        return InMemoryState()
    try:
        import redis  # type: ignore

        client = redis.Redis.from_url(
            url,
            decode_responses=True,
            socket_timeout=2,
            socket_connect_timeout=2,
        )
        client.ping()
        logger.info("Using Redis shared state for rate limits, tickets, sessions, and lockout.")
        return RedisState(client)
    except Exception as exc:  # pragma: no cover - depends on deployment
        logger.warning(
            "NETWATCH_REDIS_URL is set but Redis is unavailable (%s). Falling back to "
            "in-memory state; multi-process deployments will NOT share sessions or limits.",
            exc,
        )
        return InMemoryState()


state = _build_state()


def reset_state() -> None:
    """Clear all security state. Intended for tests and controlled resets."""
    state.reset()


__all__ = ["InMemoryState", "RedisState", "state", "reset_state"]
