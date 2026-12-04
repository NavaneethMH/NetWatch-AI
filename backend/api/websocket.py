"""WebSocket Telemetry Endpoint (Phase 5)"""
from typing import Optional
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Query, status
from backend.core.config import settings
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


def _validate_ws_key(websocket: WebSocket) -> bool:
    """Validate X-NetWatch-Key from WebSocket query param or header.
    Fail-closed: no configured key means deny all connections.
    """
    configured_key = settings.API_KEY.strip()
    if not configured_key:
        logger.error("WebSocket connection rejected: NETWATCH_API_KEY is not configured.")
        return False

    # Try query param first (browsers can't set custom headers on WebSocket), then header
    provided_key = websocket.query_params.get("key") or websocket.headers.get("x-netwatch-key")
    if not provided_key:
        logger.warning("WebSocket connection rejected: missing X-NetWatch-Key.")
        return False

    if not hmac_compare(provided_key.strip(), configured_key):
        logger.warning("WebSocket connection rejected: invalid X-NetWatch-Key.")
        return False
    return True


def hmac_compare(a: str, b: str) -> bool:
    """Constant-time comparison wrapper."""
    import hmac as _hmac
    return _hmac.compare_digest(a, b)


@router.websocket("/ws/telemetry")
async def websocket_telemetry_endpoint(
    websocket: WebSocket,
    key: Optional[str] = Query(None, alias="key", description="Operator API key"),
):
    """Real-time live telemetry stream.
    Requires X-NetWatch-Key (via ?key= query param or header) before accepting.
    """
    if not _validate_ws_key(websocket):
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
