"""Restarts background workers whose thread has died.

Every worker loop already survives ordinary errors. This covers the rest, so one
unexpected exception does not silence a collector until someone restarts NetWatch.

A worker with ``recover_if_stalled()`` (the CPU and network samplers) also gets a
hung thread replaced, within that worker's bounds. For the others a hung thread
cannot be restarted safely; the health check reports it as stale.
"""
from __future__ import annotations

import logging
import threading
from typing import Any, Dict, Mapping, Optional

logger = logging.getLogger("netwatch.supervisor")


class WorkerSupervisor:
    """Workers need ``start()``, ``_is_running`` and ``_thread``."""

    def __init__(self, workers: Mapping[str, Any], interval: float = 10.0):
        self._workers = workers
        self.interval = interval
        self.restarts: Dict[str, int] = {}
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="WorkerSupervisor")
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Call before stopping the workers, so none is brought back during shutdown."""
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=timeout)

    def _run(self) -> None:
        while not self._stop_event.wait(timeout=self.interval):
            self.check()

    def check(self) -> None:
        for name, worker in self._workers.items():
            thread = worker._thread
            if self._stop_event.is_set() or not worker._is_running or thread is None:
                continue
            if thread.is_alive():
                # Workers that can replace a hung thread do so within their own bounds.
                recover = getattr(worker, "recover_if_stalled", None)
                if recover is not None and recover():
                    self.restarts[name] = self.restarts.get(name, 0) + 1
                continue
            logger.error("Background worker '%s' died. Restarting it.", name)
            self.restarts[name] = self.restarts.get(name, 0) + 1
            try:
                worker._is_running = False  # start() ignores a worker marked as running
                worker.start()
                if self._stop_event.is_set():
                    worker.stop()  # shutdown began while this was starting
            except Exception:
                worker._is_running = True  # still wanted: report it as failed and try again
                logger.exception("Could not restart background worker '%s'.", name)
