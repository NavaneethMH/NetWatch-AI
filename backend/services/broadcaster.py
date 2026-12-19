"""WebSocket Connection Manager and Telemetry Broadcaster (Phase 5)
Provides an in-memory pub-sub dispatcher that sends the latest sampled telemetry
from the existing sampling engine to all active client connections without re-sampling.
Ensures slow or stalled clients are isolated with strict per-client timeouts so they
cannot block or delay telemetry delivery to other connected clients.
"""
from dataclasses import dataclass
from fastapi import WebSocket
from typing import Any, Callable, Dict, List, Optional
import asyncio
import logging
import json
import time
from backend.core.config import settings

logger = logging.getLogger("netwatch.broadcaster")

@dataclass(frozen=True)
class _Client:
    # May block (shared state can live in Redis), so never call it on the loop.
    is_authorized: Callable[[], bool]
    loop: asyncio.AbstractEventLoop


def _check_access(client: _Client) -> Optional[bool]:
    """True or False, or None when access could not be checked.

    Callers must treat None as no access. It is separate only so the client can
    be told to retry instead of being told its session ended.
    """
    try:
        return client.is_authorized()
    except Exception as exc:
        logger.warning("WebSocket access check failed; closing the connection: %s", exc)
        return None


class TelemetryBroadcaster:
    """Manages active WebSocket connections and broadcasts telemetry payloads.
    Caches the latest real snapshot and isolates slow clients via asyncio.gather and send timeouts.

    Every connection keeps the access check it was admitted with. It is repeated
    before each broadcast and on demand (``close_revoked``), so signing out ends
    live streams on the server rather than relying on the client to leave.
    """

    def __init__(self, max_clients: Optional[int] = None):
        self._active_connections: Dict[WebSocket, _Client] = {}
        self._lock = asyncio.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._latest_payload: Optional[Dict[str, Any]] = None
        self._latest_mono: float = 0.0
        self.max_clients = max_clients if max_clients is not None else settings.WS_MAX_CLIENTS

    def set_loop(self, loop: asyncio.AbstractEventLoop):
        self._loop = loop

    def set_latest_payload(self, payload: Dict[str, Any]):
        """Caches the latest real persisted sample payload."""
        self._latest_payload = payload
        self._latest_mono = time.monotonic()

    def get_latest_payload(self) -> Optional[Dict[str, Any]]:
        return self._latest_payload

    def latest_age_seconds(self) -> float:
        """Seconds since the cached payload was sampled."""
        return round(max(0.0, time.monotonic() - self._latest_mono), 1)

    async def connect(self, websocket: WebSocket, is_authorized: Callable[[], bool]) -> bool:
        """Atomically checks capacity and registers websocket client.
        If at capacity, closes with policy violation code 4003 (or 4408) and returns False.
        ``is_authorized`` is repeated for as long as the connection lives.
        """
        client = _Client(is_authorized, asyncio.get_running_loop())
        async with self._lock:
            if len(self._active_connections) >= self.max_clients:
                logger.warning(
                    f"WebSocket connection rejected: reached max client limit ({self.max_clients})."
                )
                # 4003 is standard WebSocket Policy Violation / Maximum Connections Exceeded
                await websocket.close(code=4003, reason="Maximum connections exceeded")
                return False

            await websocket.accept()
            self._active_connections[websocket] = client
            logger.info(f"WebSocket client connected. Active clients: {len(self._active_connections)}/{self.max_clients}")

        # A sign-out between the handshake check and registration would have
        # missed this socket, so check again now that close_revoked can see it.
        return await self.revalidate(websocket)

    def disconnect(self, websocket: WebSocket) -> bool:
        """Drop a client. Returns False if it was already gone. Thread-safe."""
        if self._active_connections.pop(websocket, None) is None:
            return False
        logger.info(f"WebSocket client disconnected. Active clients: {len(self._active_connections)}/{self.max_clients}")
        return True

    def is_registered(self, websocket: WebSocket) -> bool:
        return websocket in self._active_connections

    async def revalidate(self, websocket: WebSocket) -> bool:
        """Confirm a client may stay connected; close it if not."""
        client = self._active_connections.get(websocket)
        if client is None:
            return False
        access = await asyncio.to_thread(_check_access, client)
        if access:
            return self.is_registered(websocket)
        if self.disconnect(websocket):
            await self._close_without_access(websocket, access)
        return False

    def close_revoked(self) -> None:
        """Cut off every client whose access has ended. Callable from any thread.

        Clients are unregistered before this returns, so nothing more is sent to
        them; the close frames follow on their event loops.
        """
        access: Optional[bool] = True
        for websocket, client in list(self._active_connections.items()):
            # After one failed check the rest would fail too, each after a timeout.
            if access is not None:
                access = _check_access(client)
            if access or not self.disconnect(websocket):
                continue
            closing = self._close_without_access(websocket, access)
            try:
                asyncio.run_coroutine_threadsafe(closing, client.loop)
            except RuntimeError:  # loop already closed, and the socket with it
                closing.close()

    async def _close_evicted(self, websocket: WebSocket) -> None:
        """Close a dropped client so it notices and reconnects.

        Without this, an evicted socket stays open: the client believes it is
        live but never receives another frame. Code 1013 ("try again later")
        makes the dashboard reconnect with backoff.
        """
        await self._close(websocket, 1013, "Client too slow; reconnect")

    async def _close_without_access(self, websocket: WebSocket, access: Optional[bool]) -> None:
        """Code 1008 makes the dashboard ask for sign-in; 1013 makes it retry."""
        if access is None:
            await self._close(websocket, 1013, "Access check unavailable; reconnect")
        else:
            await self._close(websocket, 1008, "Session ended")

    async def _close(self, websocket: WebSocket, code: int, reason: str) -> None:
        """Close within a bound, so a stalled peer cannot hold up the caller."""
        try:
            await asyncio.wait_for(websocket.close(code=code, reason=reason), timeout=1.0)
        except Exception:
            pass

    def broadcast_sync(self, payload: Dict[str, Any]):
        """Thread-safe invocation to broadcast a payload from the background storage thread."""
        self.set_latest_payload(payload)
        if not self._active_connections:
            return

        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self.broadcast(payload), self._loop)

    async def _send_to_client_with_timeout(self, websocket: WebSocket, text_data: str) -> Optional[WebSocket]:
        """Sends data to an individual client with a 1.5-second timeout.
        Returns the websocket if it failed or timed out so it can be evicted without blocking others.
        """
        if not self.is_registered(websocket):
            return None  # signed out since this broadcast began
        try:
            # 1.5s timeout prevents a slow/stalled client from blocking broadcast to others
            await asyncio.wait_for(websocket.send_text(text_data), timeout=1.5)
            return None
        except Exception:
            return websocket

    async def broadcast(self, payload: Dict[str, Any]):
        """Sends JSON payload concurrently to all connected clients using isolated per-client tasks."""
        if not self._active_connections:
            return

        # Catches sessions that expired or were revoked by another process.
        await asyncio.to_thread(self.close_revoked)

        text_data = json.dumps(payload)
        connections: List[WebSocket] = list(self._active_connections)

        # Broadcast in parallel to all clients
        results = await asyncio.gather(
            *(self._send_to_client_with_timeout(ws, text_data) for ws in connections),
            return_exceptions=True
        )

        # Drop dead or timed-out connections, then close them so the peer
        # reconnects instead of silently receiving nothing.
        evicted = [res for res in results if isinstance(res, WebSocket) and self.disconnect(res)]
        if evicted:
            await asyncio.gather(
                *(self._close_evicted(ws) for ws in evicted), return_exceptions=True
            )

# Global singleton broadcaster instance
broadcaster = TelemetryBroadcaster()
