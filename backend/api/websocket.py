"""WebSocket Telemetry Endpoint (Phase 5)"""
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status
from backend.core.config import settings
from backend.core.security import (
    SESSION_COOKIE_NAME,
    consume_ws_ticket,
    origin_is_allowed,
    validate_header_key,
    verify_session_token,
)
from backend.services.broadcaster import broadcaster
from backend.services.system_service import system_service
from backend.services.network_service import network_service
from backend.collectors.latency import latency_collector
from backend.services.alert_service import alert_service
from backend.services.health_score_service import health_score_service
from datetime import datetime, timezone
import logging

logger = logging.getLogger("netwatch.ws")
router = APIRouter()


def _validate_ws_auth(websocket: WebSocket) -> bool:
    """Authorize a WebSocket handshake. Fail-closed.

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
        return False

    # Browsers attach Origin to every WebSocket handshake but do not apply CORS
    # to it, so a foreign page could otherwise ride the user's session cookie
    # (cross-site WebSocket hijacking). Non-browser clients send no Origin and
    # authenticate with the header key or a ticket instead.
    origin = websocket.headers.get("origin")
    if origin and not origin_is_allowed(origin):
        logger.warning("WebSocket connection rejected: origin %r is not allowed.", origin)
        return False

    ticket = websocket.query_params.get("ticket")
    if ticket:
        if consume_ws_ticket(ticket):
            return True
        logger.warning("WebSocket connection rejected: invalid or expired ticket.")
        return False

    if verify_session_token(websocket.cookies.get(SESSION_COOKIE_NAME)):
        return True

    if validate_header_key(websocket.headers.get("x-netwatch-key")):
        return True

    logger.warning("WebSocket connection rejected: missing or invalid credentials.")
    return False


@router.websocket("/ws/telemetry")
async def websocket_telemetry_endpoint(websocket: WebSocket):
    """Real-time live telemetry stream.

    Requires a valid session cookie, a single-use ticket, or the operator header
    before the connection is accepted.
    """
    if not _validate_ws_auth(websocket):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Authentication required")
        return

    accepted = await broadcaster.connect(websocket)
    if not accepted:
        return

    # 1. Provide initial snapshot reusing the latest real sample_id if available
    try:
        latest = broadcaster.get_latest_payload()
        if latest:
            snapshot_payload = dict(latest)
            snapshot_payload["type"] = "snapshot"
        else:
            sys_snap = system_service.get_current_system_telemetry()
            net_snap = network_service.get_current_network_throughput()
            lat_snap = latency_collector.collect()
            alert_summary = alert_service.get_summary()
            health_score = health_score_service.calculate_score(sys_snap, net_snap, lat_snap, alert_summary)
            snapshot_payload = {
                "type": "snapshot",
                "sample_id": "initial-bootstrap",
                "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "system": sys_snap.model_dump(),
                "network": net_snap.model_dump(),
                "latency": lat_snap.model_dump(),
                "health_score": health_score.model_dump(),
                "alerts_summary": alert_summary.model_dump()
            }
        await websocket.send_json(snapshot_payload)
    except Exception as e:
        logger.warning(f"Failed to send initial telemetry snapshot: {e}")

    try:
        while True:
            # Keep connection open; receive client pings/messages if sent
            data = await websocket.receive_text()
            if data == "ping":
                await websocket.send_text("pong")
    except WebSocketDisconnect:
        broadcaster.disconnect(websocket)
    except Exception as e:
        logger.info(f"WebSocket closed: {e}")
        broadcaster.disconnect(websocket)
