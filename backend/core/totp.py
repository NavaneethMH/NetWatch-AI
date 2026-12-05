# -*- coding: utf-8 -*-
"""Minimal RFC 6238 TOTP implementation (stdlib only).

No third-party dependency is required. The secret is base32 (the format used by
Google Authenticator, Authy, 1Password, etc.). Only a single shared operator
account exists, so enrollment is simply generating a secret and storing it in
``NETWATCH_TOTP_SECRET``.

Generate a secret::

    python -c "from backend.core.totp import generate_secret; print(generate_secret())"
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from typing import Optional

_DEFAULT_STEP = 30
_DEFAULT_DIGITS = 6


def generate_secret(length: int = 20) -> str:
    """Return a fresh base32-encoded TOTP secret (no padding)."""
    if length < 10:
        raise ValueError("TOTP secret length must be at least 10 bytes")
    return base64.b32encode(secrets.token_bytes(length)).decode("ascii").rstrip("=")


def _decode_secret(secret: str) -> bytes:
    normalized = secret.strip().replace(" ", "").upper()
    if not normalized:
        raise ValueError("TOTP secret is empty")
    padding = "=" * (-len(normalized) % 8)
    return base64.b32decode(normalized + padding, casefold=True)


def totp_code(
    secret: str,
    for_time: Optional[float] = None,
    step: int = _DEFAULT_STEP,
    digits: int = _DEFAULT_DIGITS,
) -> str:
    """Compute the TOTP code for a given instant."""
    timestamp = int(for_time if for_time is not None else time.time())
    counter = timestamp // step
    digest = hmac.new(
        _decode_secret(secret), struct.pack(">Q", counter), hashlib.sha1
    ).digest()
    offset = digest[-1] & 0x0F
    truncated = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(truncated % (10 ** digits)).zfill(digits)


def verify_totp(
    secret: str,
    code: Optional[str],
    now: Optional[float] = None,
    step: int = _DEFAULT_STEP,
    digits: int = _DEFAULT_DIGITS,
    window: int = 1,
) -> bool:
    """Constant-time TOTP verification with +/- ``window`` steps of clock skew.

    Returns False for malformed secrets or codes rather than raising, so callers
    can fail closed without leaking parser details.
    """
    if not secret or not code:
        return False
    candidate = code.strip().replace(" ", "")
    if len(candidate) != digits or not candidate.isdigit():
        return False

    current = now if now is not None else time.time()
    try:
        for offset in range(-window, window + 1):
            expected = totp_code(
                secret, for_time=current + offset * step, step=step, digits=digits
            )
            if hmac.compare_digest(candidate, expected):
                return True
    except (ValueError, TypeError, base64.binascii.Error):  # type: ignore[attr-defined]
        return False
    return False


__all__ = ["generate_secret", "totp_code", "verify_totp"]
