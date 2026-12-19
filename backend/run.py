"""NetWatch AI backend launcher.

This entry point exists so the batch/shell launchers inherit the same
configuration the application sees, including the optional TLS settings loaded
from ``backend/.env``. Uvicorn's CLI cannot read those values itself.

Usage::

    python -m backend.run

Environment:
    NETWATCH_HOST  Bind address (default 127.0.0.1). The Vite dev server proxies
                   /api and /ws, so LAN dashboard users do not need the backend
                   exposed. Set 0.0.0.0 only to reach the API directly from
                   other machines, ideally with TLS enabled.
    NETWATCH_PORT  Bind port (default 8000)
    NETWATCH_SSL_CERTFILE / NETWATCH_SSL_KEYFILE  Enable HTTPS when both are set
"""
import logging
import os

import uvicorn

from backend.core.config import settings


def check_transport(host: str) -> None:
    """Refuse half a TLS setup, and warn before the key crosses the network in clear."""
    if bool(settings.SSL_CERTFILE) != bool(settings.SSL_KEYFILE):
        raise SystemExit(
            "Set both NETWATCH_SSL_CERTFILE and NETWATCH_SSL_KEYFILE, or neither. "
            "With only one, NetWatch would serve plain HTTP."
        )
    if not settings.SSL_CERTFILE and host not in {"127.0.0.1", "localhost", "::1"}:
        logging.getLogger("netwatch.run").warning(
            "Listening on %s without HTTPS. Anyone on the network path can read the operator "
            "key. Set NETWATCH_SSL_CERTFILE and NETWATCH_SSL_KEYFILE, or use a TLS proxy.", host,
        )


def main(reload: bool = False) -> None:
    host = os.getenv("NETWATCH_HOST", "").strip() or "127.0.0.1"
    check_transport(host)
    tls_kwargs = {}
    if settings.SSL_CERTFILE and settings.SSL_KEYFILE:
        tls_kwargs = {
            "ssl_certfile": settings.SSL_CERTFILE,
            "ssl_keyfile": settings.SSL_KEYFILE,
        }

    uvicorn.run(
        "backend.main:app",
        host=host,
        port=int(os.getenv("NETWATCH_PORT", "").strip() or "8000"),
        # Single-worker is a hard requirement for the in-process state backend.
        workers=1,
        reload=reload,
        # Open live streams must not hold up a restart.
        timeout_graceful_shutdown=10,
        # Uvicorn resolves the real client address from X-Forwarded-For, reading
        # from the right and only through proxies listed here.
        proxy_headers=True,
        forwarded_allow_ips=settings.TRUSTED_PROXIES,
        **tls_kwargs,
    )


if __name__ == "__main__":
    main()
