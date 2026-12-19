"""Serves the built dashboard (``frontend/dist``) from the API process.

One address for pages, API and live stream needs no second web server, and lets
the browser refuse everything that does not come from that address.
"""
from __future__ import annotations

import logging
import mimetypes
from pathlib import Path
from typing import Optional

from starlette.exceptions import HTTPException
from starlette.middleware.gzip import GZipMiddleware
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp

from backend.core.config import BASE_DIR

logger = logging.getLogger("netwatch.dashboard")

DIST_DIR = BASE_DIR.parent / "frontend" / "dist"

# Inline styles are allowed because React and the charts set style attributes.
DASHBOARD_POLICY = "; ".join((
    "default-src 'none'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",
    "font-src 'self'",
    "img-src 'self' data:",
    "connect-src 'self'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
))

_API_PREFIXES = ("/api", "/ws", "/docs", "/redoc", "/openapi")

# Windows takes these from the registry, where other software can change them. A
# wrong type plus "nosniff" would leave a blank page.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("font/woff2", ".woff2")


def is_dashboard_path(path: str) -> bool:
    """Everything outside the API, the live stream and the API documentation."""
    return not path.startswith(_API_PREFIXES)


_ERROR_INVALID_NAME = 123


class _DashboardFiles(StaticFiles):
    async def get_response(self, path, scope):
        try:
            return await super().get_response(path, scope)
        except OSError as exc:
            # Windows rejects names such as "a*b" outright. Nobody needs to be signed in
            # to ask for one, so it must not fill the log with tracebacks.
            if getattr(exc, "winerror", None) == _ERROR_INVALID_NAME:
                raise HTTPException(status_code=404) from exc
            raise

    def file_response(self, full_path, stat_result, scope, status_code=200):
        response = super().file_response(full_path, stat_result, scope, status_code)
        # Names under assets/ contain a hash of their content, so they never change.
        # index.html does, and must be checked again or an update would not show up.
        is_asset = Path(full_path).parent.name == "assets"
        response.headers["Cache-Control"] = (
            "public, max-age=31536000, immutable" if is_asset else "no-cache"
        )
        return response


def dashboard_files(directory: Path = DIST_DIR) -> Optional[ASGIApp]:
    """The dashboard as a mountable app, or None when it has not been built."""
    if not (directory / "index.html").is_file():
        logger.warning(
            "The dashboard is not built, so only the API is available. "
            "Run 'npm ci' and 'npm run build' in the frontend folder, then restart."
        )
        return None
    return GZipMiddleware(_DashboardFiles(directory=directory, html=True), minimum_size=1024)
