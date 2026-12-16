# -*- coding: utf-8 -*-
"""Packet loss and reachability, judged over several probes.

One probe sends only a few pings, so a single lost ping already reads as 25%
loss. These rules look at a window of probes and count each probe once, however
often the alert loop sees it.
"""
from collections import deque
from typing import Deque, List, Optional, Tuple

from backend.core.config import settings
from backend.detection.findings import Finding, Verdict
from backend.schemas.latency import LatencySnapshot

UNREACHABLE = "TARGET_UNREACHABLE"
PACKET_LOSS = "PACKET_LOSS_HIGH"


def _max_gap_seconds() -> float:
    """Probes further apart than this are not one period: the PC slept, or the app
    was paused. Follows the probe interval, which can be set above a minute."""
    return max(60.0, 3.0 * settings.PING_INTERVAL_SECONDS)


class ConnectivityMonitor:
    """Turns a stream of latency snapshots into verdicts, one per new probe."""

    def __init__(self) -> None:
        self._target: Optional[str] = None
        self._last_probe_id: Optional[str] = None
        self._last_ts = 0.0
        self._reset()

    def _reset(self) -> None:
        # (packets sent, packets received) of recent probes.
        self._window: Deque[Tuple[int, int]] = deque(maxlen=max(1, settings.ALERT_LOSS_WINDOW_PROBES))
        self._failed_in_a_row = 0
        self._good_in_a_row = 0
        self._unreachable = False

    def observe(self, snap: LatencySnapshot) -> List[Verdict]:
        """Judge a snapshot. Returns nothing when it holds no new probe."""
        if snap.status == "WARMING_UP" or not snap.probe_id or snap.probe_id == self._last_probe_id:
            return []
        if snap.target != self._target or abs(snap.timestamp - self._last_ts) > _max_gap_seconds():
            self._reset()
        self._target = snap.target
        self._last_probe_id = snap.probe_id
        self._last_ts = snap.timestamp

        verdicts = self._judge_reachability(snap)
        # While the target is down, loss would only repeat the same alert.
        if not self._unreachable:
            verdicts += self._judge_loss(snap)
        return verdicts

    def _judge_reachability(self, snap: LatencySnapshot) -> List[Verdict]:
        if snap.is_reachable:
            self._failed_in_a_row = 0
            self._good_in_a_row += 1
            needed = max(1, settings.ALERT_UNREACHABLE_PROBES)
            if self._unreachable and self._good_in_a_row < needed:
                return []  # one reply during an outage is not a recovery
            self._unreachable = False
            return [Verdict(UNREACHABLE, snap.target)] if self._good_in_a_row >= needed else []

        self._good_in_a_row = 0
        self._failed_in_a_row += 1
        if self._failed_in_a_row < max(1, settings.ALERT_UNREACHABLE_PROBES):
            return []
        if not self._unreachable:
            self._unreachable = True
            # Loss is judged afresh after the outage, not on the outage itself.
            self._window.clear()
        no_result = snap.status == "ERROR"
        return [Verdict(UNREACHABLE, snap.target, Finding(
            alert_type=UNREACHABLE,
            source=snap.target,
            severity="CRITICAL",
            message=(
                f"{snap.target} could not be probed {self._failed_in_a_row} times in a row"
                if no_result else
                f"{snap.target} did not answer {self._failed_in_a_row} probes in a row"
            ),
            metric_name="is_reachable",
            observed_value=0.0,
            threshold_value=1.0,
            evidence=(
                ("Failed probes in a row", str(self._failed_in_a_row)),
                ("Needed for an alert", str(settings.ALERT_UNREACHABLE_PROBES)),
                ("Last probe", "Could not run" if no_result else f"0 of {snap.packets_sent} pings answered"),
            ),
        ))]

    def _judge_loss(self, snap: LatencySnapshot) -> List[Verdict]:
        if snap.packet_loss_percent is None or snap.packets_sent <= 0:
            return []  # the probe did not run, which is not evidence of loss
        self._window.append((snap.packets_sent, snap.packets_received))

        sent = sum(s for s, _ in self._window)
        lost = sent - sum(r for _, r in self._window)
        bad = sum(1 for s, r in self._window if r < s)
        loss = 100.0 * lost / sent

        severity = None
        if loss >= settings.ALERT_PACKET_LOSS_CRITICAL and bad >= settings.ALERT_LOSS_CRITICAL_BAD_PROBES:
            severity, limit = "CRITICAL", settings.ALERT_PACKET_LOSS_CRITICAL
        elif loss >= settings.ALERT_PACKET_LOSS_WARNING and bad >= settings.ALERT_LOSS_MIN_BAD_PROBES:
            severity, limit = "WARNING", settings.ALERT_PACKET_LOSS_WARNING

        if severity is None:
            # Clearing needs a lower loss than raising, and enough probes to tell.
            enough = len(self._window) * 2 >= self._window.maxlen
            cleared = enough and loss < settings.ALERT_PACKET_LOSS_CLEAR
            return [Verdict(PACKET_LOSS, snap.target)] if cleared else []

        return [Verdict(PACKET_LOSS, snap.target, Finding(
            alert_type=PACKET_LOSS,
            source=snap.target,
            severity=severity,
            message=(
                f"{loss:.0f}% of pings to {snap.target} were lost over the last "
                f"{len(self._window)} probes"
            ),
            metric_name="packet_loss_percent",
            observed_value=round(loss, 1),
            threshold_value=limit,
            evidence=(
                ("Pings lost", f"{lost} of {sent}"),
                ("Probes with loss", f"{bad} of {len(self._window)}"),
                ("Limit", f"{limit:g}% with loss in at least "
                          f"{settings.ALERT_LOSS_CRITICAL_BAD_PROBES if severity == 'CRITICAL' else settings.ALERT_LOSS_MIN_BAD_PROBES} probes"),
                ("Clears when", f"Loss falls below {settings.ALERT_PACKET_LOSS_CLEAR:g}%"),
            ),
        ))]
