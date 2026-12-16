# -*- coding: utf-8 -*-
"""What a detection rule reports. Rules decide; the alert service persists."""
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

# Lowest to highest. The dashboard shows them as Low, Medium, High and Critical.
SEVERITY_ORDER = ("INFO", "MEDIUM", "WARNING", "CRITICAL")


def severity_rank(severity: str) -> int:
    return SEVERITY_ORDER.index(severity) if severity in SEVERITY_ORDER else 0


@dataclass(frozen=True)
class Finding:
    """One condition that is true now, with the numbers that show it."""

    alert_type: str
    source: str
    severity: str
    message: str
    metric_name: str
    observed_value: Optional[float] = None
    threshold_value: Optional[float] = None
    # (label, value) pairs, shown as they are.
    evidence: Tuple[Tuple[str, str], ...] = ()
    # False for conditions that stay at their severity however long they last.
    escalates: bool = True


@dataclass(frozen=True)
class Verdict:
    """A rule's decision about one condition. ``finding`` is None when it cleared."""

    alert_type: str
    source: str
    finding: Optional[Finding] = None


@dataclass
class ThreatReport:
    """Result of one evaluation of the threat rules."""

    findings: List[Finding] = field(default_factory=list)
    # When each rule's telemetry became usable. A type that is missing here could
    # not be checked, so its silence says nothing.
    available_since: Dict[str, float] = field(default_factory=dict)
    # The same for single conditions, by (type, source), where it differs from the
    # type. None means this one cannot be checked at the moment.
    source_since: Dict[Tuple[str, str], Optional[float]] = field(default_factory=dict)

    def watched_since(self, alert_type: str, source: str) -> Optional[float]:
        return self.source_since.get((alert_type, source), self.available_since.get(alert_type))
