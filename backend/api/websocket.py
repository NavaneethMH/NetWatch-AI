"""WebSocket Telemetry Endpoint (Phase 5)"""
from typing import Optional

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status
from backend.core.config import settings
from backend.core.security import (
    SESSION_COOKIE_NAME,
    AccessGrant,
    _get_client_ip,
    check_rate_limit,
    consume_ws_ticket,
    grant_for_key,
    grant_for_session,
    origin_is_allowed,
    validate_header_key,
)
from backend.services.broadcaster import broadcaster
from backend.services.system_service import system_service
from backend.services.network_service import network_service
from backend.collectors.latency import latency_collector
from backend.services.alert_service import alert_service
from backend.services.health_score_service import health_score_service
from datetime import datetime, timezone
import asyncio
import logging

logger = logging.getLogger("netwatch.ws")
router = APIRouter()


def _authorize_handshake(websocket: WebSocket) -> Optional[AccessGrant]:
    """Authorize a WebSocket handshake. Fail-closed: None means refused.

    The returned grant stays with the connection so access can be re-checked
    while it is open.

    Accepted credentials, in order:
    1. A single-use ticket from ``POST /api/auth/ws-ticket`` (``?ticket=...``).
       Browsers cannot set custom headers on WebSocket handshakes, and tickets
       keep the long-lived operator key out of URLs and access logs.
    2. The HttpOnly session cookie set by ``POST /api/auth/session``. Same-origin
       handshakes send cookies automatically.
    3. The ``X-NetWatch-Key`` header, for non-browser clients and test tooling.

    The raw operator key is deliberately NOT accepted as a query parameter.
    Handshakes carrying an Origin outside ``CORS_ORIGINS`` are refused before
    any credential (including a single-use ticket) is consumed.
    """
    if not settings.API_KEY.strip():
        logger.error("WebSocket connection rejected: NETWATCH_API_KEY is not configured.")
        return None

    # Browsers attach Origin to every WebSocket handshake but do not apply CORS
    # to it, so a foreign page could otherwise ride the user's session cookie
    # (cross-site WebSocket hijacking). Non-browser clients send no Origin and
    # authenticate with the header key or a ticket instead.
    origin = websocket.headers.get("origin")
    if origin and not origin_is_allowed(origin):
        logger.warning("WebSocket connection rejected: origin %r is not allowed.", origin)
        return None

    ticket = websocket.query_params.get("ticket")
    if ticket:
        grant = consume_ws_ticket(ticket)
        if grant is None:
            logger.warning("WebSocket connection rejected: invalid or expired ticket.")
        return grant

    grant = grant_for_session(websocket.cookies.get(SESSION_COOKIE_NAME))
    if grant is not None:
        return grant

    header_key = websocket.headers.get("x-netwatch-key")
    if header_key is not None:
        # The HTTP middleware does not see WebSockets, so limit key guesses here.
        if not check_rate_limit(_get_client_ip(websocket)):
            logger.warning("WebSocket connection rejected: rate limit exceeded.")
            return None
        if validate_header_key(header_key):
            return grant_for_key()

    logger.warning("WebSocket connection rejected: missing or invalid credentials.")
    return None


def _bootstrap_snapshot() -> dict:
    """First snapshot for a client that connects before the first sample."""
    sys_snap = system_service.get_current_system_telemetry()
    net_snap = network_service.get_current_network_throughput()
    lat_snap = latency_collector.collect()
    alert_summary = alert_service.get_summary()
    health_score = health_score_service.calculate_score(sys_snap, net_snap, lat_snap, alert_summary)
    return {
        "type": "snapshot",
        "sample_id": "initial-bootstrap",
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "system": sys_snap.model_dump(),
        "network": net_snap.model_dump(),
        "latency": lat_snap.model_dump(),
        "health_score": health_score.model_dump(),
        "alerts_summary": alert_summary.model_dump(),
    }


@router.websocket("/ws/telemetry")
async def websocket_telemetry_endpoint(websocket: WebSocket):
    """Real-time live telemetry stream.

    Requires a valid session cookie, a single-use ticket, or the operator header
    before the connection is accepted. The stream closes with code 1008 once that
    access ends: on sign-out, on "sign out everywhere", or when the session expires.
    """
    grant = _authorize_handshake(websocket)
    if grant is None:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Authentication required")
        return

    accepted = await broadcaster.connect(websocket, grant.is_active)
    if not accepted:
        return

    # 1. Provide initial snapshot reusing the latest real sample_id if available
    try:
        latest = broadcaster.get_latest_payload()
        if latest:
            snapshot_payload = dict(latest)
            snapshot_payload["type"] = "snapshot"
            # If sampling has stopped, the client must not take this for fresh data.
            snapshot_payload["age_seconds"] = round(
                broadcaster.latest_age_seconds() + latest.get("age_seconds", 0.0), 1
            )
        else:
            # Reads the host and the database, so keep it off the event loop.
            snapshot_payload = await asyncio.to_thread(_bootstrap_snapshot)
        # Building the snapshot can take a moment; do not send it after a sign-out.
        if broadcaster.is_registered(websocket):
            await websocket.send_json(snapshot_payload)
    except Exception as e:
        logger.warning(f"Failed to send initial telemetry snapshot: {e}")

    try:
        while True:
            # Keep connection open; receive client pings/messages if sent
            data = await websocket.receive_text()
            if not await broadcaster.revalidate(websocket):
                break
            if data == "ping":
                await websocket.send_text("pong")
    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.info(f"WebSocket closed: {e}")
    finally:
        broadcaster.disconnect(websocket)
