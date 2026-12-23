"""A background sampling thread that the supervisor can restart, and replace if it hangs.

Used by the CPU and network samplers, whose readings everything else depends on.

* Every error inside a pass is logged once, then again when sampling works again,
  and the loop keeps going. A failure never ends the thread silently.
* ``start()``, ``stop()``, ``_is_running`` and ``_thread`` are what
  ``WorkerSupervisor`` needs to restart a thread that died.
* ``recover_if_stalled()`` replaces a thread that is alive but has not begun a pass
  for too long, for example stuck inside an operating-system call. A Python thread
  cannot be killed, so the stuck one is left to finish; when it does, it sees it was
  replaced and exits without saving anything. Replacement is bounded: never while an
  earlier replaced thread is still running, and at most once per cooldown.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Optional, Union

logger = logging.getLogger("netwatch.collectors.sampler")

# At most one replacement per sampler in this many seconds.
REPLACEMENT_COOLDOWN_SECONDS = 60.0


class BackgroundSampler:
    """Subclasses call ``_init_sampler()`` and implement ``_sample_step(generation)``."""

    def _init_sampler(
        self, name: str, retry_seconds: float, stall_after_seconds: Union[float, Callable[[], float]]
    ) -> None:
        """``stall_after_seconds`` may be a function, for a limit that follows a setting."""
        self._sampler_name = name
        self._retry_seconds = retry_seconds
        self._stall_after_seconds = stall_after_seconds
        self._sampler_lock = threading.Lock()
        self._generation = 0
        self._is_running = False
        self._thread: Optional[threading.Thread] = None
        self._abandoned: Optional[threading.Thread] = None
        self._last_replacement: Optional[float] = None
        self._heartbeat = time.monotonic()
        self._step_failing = False

    @property
    def _sampler_thread(self) -> Optional[threading.Thread]:
        """The current sampling thread (older name)."""
        return self._thread

    # ─── Lifecycle ────────────────────────────────────────────────────────────
    def start(self) -> None:
        with self._sampler_lock:
            if self._is_running:
                return
            self._launch()
            self._is_running = True

    def stop(self, timeout: float = 2.0) -> None:
        with self._sampler_lock:
            self._is_running = False
            self._generation += 1  # the running loop exits after its current pass
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)

    def _launch(self) -> None:
        """Start a thread for a new generation. Call with the lock held."""
        self._generation += 1
        self._heartbeat = time.monotonic()
        thread = threading.Thread(
            target=self._run, args=(self._generation,), daemon=True, name=self._sampler_name
        )
        self._thread = thread
        thread.start()

    def _is_current(self, generation: int) -> bool:
        return generation == self._generation

    def _run(self, generation: int) -> None:
        while self._is_current(generation):
            self._heartbeat = time.monotonic()
            try:
                self._sample_step(generation)
            except Exception:
                if not self._step_failing:
                    logger.exception("%s failed. It keeps trying.", self._sampler_name)
                self._step_failing = True
                time.sleep(self._retry_seconds)
                continue
            if self._step_failing:
                logger.info("%s works again.", self._sampler_name)
                self._step_failing = False

    def _sample_step(self, generation: int) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    # ─── Hung threads ─────────────────────────────────────────────────────────
    def seconds_since_pass_began(self) -> float:
        return time.monotonic() - self._heartbeat

    def recover_if_stalled(self) -> bool:
        """Replace a hung sampling thread, within the bounds above. True if replaced."""
        with self._sampler_lock:
            thread = self._thread
            if not self._is_running or thread is None or not thread.is_alive():
                return False  # a dead thread is the supervisor's ordinary restart
            stalled_for = self.seconds_since_pass_began()
            limit = self._stall_after_seconds
            if stalled_for <= (limit() if callable(limit) else limit):
                return False
            if self._abandoned is not None and self._abandoned.is_alive():
                return False  # the last replaced thread still runs: do not pile up threads
            now = time.monotonic()
            if self._last_replacement is not None and now - self._last_replacement < REPLACEMENT_COOLDOWN_SECONDS:
                return False
            logger.error(
                "%s has not started a pass for %.0f s. Starting a replacement thread.",
                self._sampler_name, stalled_for,
            )
            self._abandoned = thread
            self._last_replacement = now
            self._launch()
            return True
