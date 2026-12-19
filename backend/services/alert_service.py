"""Deterministic Alert Engine (Phase 8)
Evaluates real telemetry snapshots against configured thresholds with consecutive-sample protection,
deduplication, and persistent lifecycle management (OPEN, ACKNOWLEDGED, RESOLVED).
"""
import time
import logging
from datetime import datetime, timezone
from typing import Dict, Tuple, Optional, List
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.detection.connectivity import ConnectivityMonitor
from backend.detection.findings import Finding, ThreatReport, Verdict, severity_rank
from backend.detection.rules import SEVERAL, merge
from backend.detection.threats import THREAT_TYPES
from backend.database.session import SessionLocal
from backend.database.alert_repository import alert_repo
from backend.schemas.alert import AlertSummary
from backend.schemas.system import SystemTelemetryResponse
from backend.schemas.network import NetworkThroughputResponse
from backend.schemas.latency import LatencySnapshot

logger = logging.getLogger("netwatch.services.alert")

# New rows one threat type may open per hour. Beyond it, further sources share one
# alert, so rotating fake addresses cannot fill the table.
MAX_NEW_THREAT_ALERTS_PER_HOUR = 10

# An indicator that could not be checked for this long is closed, with a note.
# Otherwise it would stay open forever, for example once capture rights are gone.
UNCHECKED_EXPIRES_SECONDS = 24 * 3600

class AlertConditionCheck:
    def __init__(
        self,
        alert_type: str,
        source: str,
        is_violated: bool,
        severity: str,
        message: str,
        metric_name: str,
        observed_value: Optional[float],
        threshold_value: Optional[float]
    ):
        self.alert_type = alert_type
        self.source = source
        self.is_violated = is_violated
        self.severity = severity
        self.message = message
        self.metric_name = metric_name
        self.observed_value = observed_value
        self.threshold_value = threshold_value

class AlertService:
    def __init__(self):
        self._connectivity = ConnectivityMonitor()
        self._threats_opened: Dict[str, List[float]] = {}
        # In-memory consecutive counters: (type, source) -> count
        self._violation_counts: Dict[Tuple[str, str], int] = {}
        self._clear_counts: Dict[Tuple[str, str], int] = {}
        self._last_summary = AlertSummary(
            total_active=0,
            open_count=0,
            acknowledged_count=0,
            critical_count=0,
            warning_count=0,
            info_count=0
        )

    @property
    def last_summary(self) -> AlertSummary:
        """Active-alert counts from the last successful evaluation."""
        return self._last_summary

    def evaluate_tick(
        self,
        sys_snap: SystemTelemetryResponse,
        net_snap: NetworkThroughputResponse,
        lat_snap: LatencySnapshot
    ) -> AlertSummary:
        """Evaluates live telemetry snapshots against all deterministic alert rules.
        Executed by the storage worker outside collector threads.
        """
        now_ts = time.time()
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        checks: List[AlertConditionCheck] = []

        # 1. System Host Metrics (CPU, Memory, Disk)
        # Never treat null or not ready as 0.0
        if sys_snap.cpu.is_ready and sys_snap.cpu.usage_percent is not None:
            cpu_val = sys_snap.cpu.usage_percent
            if cpu_val >= settings.ALERT_CPU_CRITICAL:
                checks.append(AlertConditionCheck(
                    alert_type="CPU_HIGH",
                    source="host",
                    is_violated=True,
                    severity="CRITICAL",
                    message=f"Host CPU utilization is critical at {cpu_val:.1f}% (threshold: {settings.ALERT_CPU_CRITICAL}%)",
                    metric_name="cpu_percent",
                    observed_value=cpu_val,
                    threshold_value=settings.ALERT_CPU_CRITICAL
                ))
            elif cpu_val >= settings.ALERT_CPU_WARNING:
                checks.append(AlertConditionCheck(
                    alert_type="CPU_HIGH",
                    source="host",
                    is_violated=True,
                    severity="WARNING",
                    message=f"Host CPU utilization is elevated at {cpu_val:.1f}% (threshold: {settings.ALERT_CPU_WARNING}%)",
                    metric_name="cpu_percent",
                    observed_value=cpu_val,
                    threshold_value=settings.ALERT_CPU_WARNING
                ))
            else:
                checks.append(AlertConditionCheck(
                    alert_type="CPU_HIGH",
                    source="host",
                    is_violated=False,
                    severity="INFO",
                    message="Host CPU utilization within normal limits",
                    metric_name="cpu_percent",
                    observed_value=cpu_val,
                    threshold_value=settings.ALERT_CPU_WARNING
                ))

        if sys_snap.memory.usage_percent is not None:
            mem_val = sys_snap.memory.usage_percent
            if mem_val >= settings.ALERT_MEMORY_CRITICAL:
                checks.append(AlertConditionCheck(
                    alert_type="MEMORY_HIGH",
                    source="host",
                    is_violated=True,
                    severity="CRITICAL",
                    message=f"Host memory utilization is critical at {mem_val:.1f}% (threshold: {settings.ALERT_MEMORY_CRITICAL}%)",
                    metric_name="memory_percent",
                    observed_value=mem_val,
                    threshold_value=settings.ALERT_MEMORY_CRITICAL
                ))
            elif mem_val >= settings.ALERT_MEMORY_WARNING:
                checks.append(AlertConditionCheck(
                    alert_type="MEMORY_HIGH",
                    source="host",
                    is_violated=True,
                    severity="WARNING",
                    message=f"Host memory utilization is elevated at {mem_val:.1f}% (threshold: {settings.ALERT_MEMORY_WARNING}%)",
                    metric_name="memory_percent",
                    observed_value=mem_val,
                    threshold_value=settings.ALERT_MEMORY_WARNING
                ))
            else:
                checks.append(AlertConditionCheck(
                    alert_type="MEMORY_HIGH",
                    source="host",
                    is_violated=False,
                    severity="INFO",
                    message="Host memory utilization within normal limits",
                    metric_name="memory_percent",
                    observed_value=mem_val,
                    threshold_value=settings.ALERT_MEMORY_WARNING
                ))

        if sys_snap.disk.usage_percent is not None:
            disk_val = sys_snap.disk.usage_percent
            if disk_val >= settings.ALERT_DISK_CRITICAL:
                checks.append(AlertConditionCheck(
                    alert_type="DISK_HIGH",
                    source="host",
                    is_violated=True,
                    severity="CRITICAL",
                    message=f"Host storage volume utilization is critical at {disk_val:.1f}% (threshold: {settings.ALERT_DISK_CRITICAL}%)",
                    metric_name="disk_percent",
                    observed_value=disk_val,
                    threshold_value=settings.ALERT_DISK_CRITICAL
                ))
            elif disk_val >= settings.ALERT_DISK_WARNING:
                checks.append(AlertConditionCheck(
                    alert_type="DISK_HIGH",
                    source="host",
                    is_violated=True,
                    severity="WARNING",
                    message=f"Host storage volume utilization is elevated at {disk_val:.1f}% (threshold: {settings.ALERT_DISK_WARNING}%)",
                    metric_name="disk_percent",
                    observed_value=disk_val,
                    threshold_value=settings.ALERT_DISK_WARNING
                ))
            else:
                checks.append(AlertConditionCheck(
                    alert_type="DISK_HIGH",
                    source="host",
                    is_violated=False,
                    severity="INFO",
                    message="Host storage volume utilization within normal limits",
                    metric_name="disk_percent",
                    observed_value=disk_val,
                    threshold_value=settings.ALERT_DISK_WARNING
                ))

        # 2. System Collector Status
        if sys_snap.collector_status != "OK":
            checks.append(AlertConditionCheck(
                alert_type="SYSTEM_COLLECTOR_DEGRADED",
                source="system_collector",
                is_violated=True,
                severity="WARNING",
                message=f"System telemetry collector is reporting degraded status: {sys_snap.collector_status}",
                metric_name="collector_status",
                observed_value=None,
                threshold_value=None
            ))
        else:
            checks.append(AlertConditionCheck(
                alert_type="SYSTEM_COLLECTOR_DEGRADED",
                source="system_collector",
                is_violated=False,
                severity="INFO",
                message="System collector operating normally",
                metric_name="collector_status",
                observed_value=None,
                threshold_value=None
            ))

        # 3. Network Collector Status
        if net_snap.status in ("RESET", "WARMING_UP", "STALE"):
            checks.append(AlertConditionCheck(
                alert_type="NETWORK_COLLECTOR_DEGRADED",
                source="network_collector",
                is_violated=True,
                severity="WARNING",
                message=f"Network throughput collector is in {net_snap.status} state",
                metric_name="network_status",
                observed_value=None,
                threshold_value=None
            ))
        else:
            checks.append(AlertConditionCheck(
                alert_type="NETWORK_COLLECTOR_DEGRADED",
                source="network_collector",
                is_violated=False,
                severity="INFO",
                message="Network throughput collector operating normally",
                metric_name="network_status",
                observed_value=None,
                threshold_value=None
            ))

        target_name = lat_snap.target or settings.PING_TARGET

        # 4. Reachability and packet loss: see ConnectivityMonitor

        # 5. High Latency (Only if reachable and latency is available)
        lat_val = lat_snap.latency_avg_ms or lat_snap.latency_last_ms
        if lat_snap.is_reachable and lat_val is not None:
            if lat_val >= settings.ALERT_LATENCY_CRITICAL_MS:
                checks.append(AlertConditionCheck(
                    alert_type="LATENCY_HIGH",
                    source=target_name,
                    is_violated=True,
                    severity="CRITICAL",
                    message=f"Network latency to {target_name} is critical at {lat_val:.1f} ms (threshold: {settings.ALERT_LATENCY_CRITICAL_MS} ms)",
                    metric_name="latency_ms",
                    observed_value=lat_val,
                    threshold_value=settings.ALERT_LATENCY_CRITICAL_MS
                ))
            elif lat_val >= settings.ALERT_LATENCY_WARNING_MS:
                checks.append(AlertConditionCheck(
                    alert_type="LATENCY_HIGH",
                    source=target_name,
                    is_violated=True,
                    severity="WARNING",
                    message=f"Network latency to {target_name} is elevated at {lat_val:.1f} ms (threshold: {settings.ALERT_LATENCY_WARNING_MS} ms)",
                    metric_name="latency_ms",
                    observed_value=lat_val,
                    threshold_value=settings.ALERT_LATENCY_WARNING_MS
                ))
            else:
                checks.append(AlertConditionCheck(
                    alert_type="LATENCY_HIGH",
                    source=target_name,
                    is_violated=False,
                    severity="INFO",
                    message=f"Latency to {target_name} is normal",
                    metric_name="latency_ms",
                    observed_value=lat_val,
                    threshold_value=settings.ALERT_LATENCY_WARNING_MS
                ))

        # 6. Stale Latency Telemetry
        if lat_snap.is_stale:
            checks.append(AlertConditionCheck(
                alert_type="LATENCY_STALE",
                source=target_name,
                is_violated=True,
                severity="WARNING",
                message=f"Latency probe data for {target_name} is stale (age: {lat_snap.probe_age_seconds}s)",
                metric_name="is_stale",
                observed_value=lat_snap.probe_age_seconds,
                threshold_value=settings.PING_INTERVAL_SECONDS * 2.5
            ))
        else:
            checks.append(AlertConditionCheck(
                alert_type="LATENCY_STALE",
                source=target_name,
                is_violated=False,
                severity="INFO",
                message=f"Latency data for {target_name} is fresh",
                metric_name="is_stale",
                observed_value=lat_snap.probe_age_seconds,
                threshold_value=settings.PING_INTERVAL_SECONDS * 2.5
            ))

        # Process all checks against database and consecutive-sample counters
        db = SessionLocal()
        try:
            for check in checks:
                self._process_condition(db, check, now_ts, now_iso)
            # Reachability and packet loss are judged per probe, not per tick.
            for verdict in self._connectivity.observe(lat_snap):
                self._apply_verdict(db, verdict, now_ts, now_iso)
            summary = alert_repo.get_active_summary(db)
            self._last_summary = summary
            return summary
        except Exception as e:
            logger.error(f"Error evaluating alerts: {e}", exc_info=True)
            db.rollback()
            return self._last_summary
        finally:
            db.close()

    def _process_condition(
        self,
        db: Session,
        check: AlertConditionCheck,
        now_ts: float,
        now_iso: str
    ):
        """Applies consecutive-sample filtering, deduplication, and resolution."""
        key = (check.alert_type, check.source)
        existing_alert = alert_repo.get_active_alert(db, check.alert_type, check.source)

        if check.is_violated:
            # Condition is currently violating
            self._clear_counts[key] = 0
            v_count = self._violation_counts.get(key, 0) + 1
            self._violation_counts[key] = v_count

            # Stale data raises an alert at once; spikes need consecutive samples
            required_violations = 1 if check.alert_type == "LATENCY_STALE" else settings.ALERT_CONSECUTIVE_SAMPLES

            if v_count >= required_violations:
                if existing_alert:
                    # Deduplication: update existing active alert (OPEN or ACKNOWLEDGED)
                    alert_repo.update_active_alert(
                        db=db,
                        alert=existing_alert,
                        observed_value=check.observed_value,
                        severity=check.severity,
                        message=check.message,
                        timestamp=now_ts,
                        timestamp_utc=now_iso
                    )
                else:
                    # Open new alert
                    alert_repo.create_alert(
                        db=db,
                        alert_type=check.alert_type,
                        severity=check.severity,
                        source=check.source,
                        message=check.message,
                        metric_name=check.metric_name,
                        observed_value=check.observed_value,
                        threshold_value=check.threshold_value,
                        timestamp=now_ts,
                        timestamp_utc=now_iso
                    )
                    logger.info(f"Opened new {check.severity} alert: {check.alert_type} on {check.source}")
        else:
            # Condition is normal
            self._violation_counts[key] = 0
            c_count = self._clear_counts.get(key, 0) + 1
            self._clear_counts[key] = c_count

            # Resolve if condition has cleared for required consecutive samples
            if existing_alert and c_count >= settings.ALERT_RESOLVE_CONSECUTIVE_SAMPLES:
                alert_repo.resolve_alert(db, existing_alert, now_ts, now_iso)
                logger.info(f"Resolved alert: {check.alert_type} on {check.source}")

    def _open_or_update(
        self, db: Session, finding: Finding, now_ts: float, now_iso: str, severity: Optional[str] = None
    ) -> None:
        """Keeps one active alert per type and source, however often it is found."""
        severity = severity or finding.severity
        existing = alert_repo.get_active_alert(db, finding.alert_type, finding.source)
        if existing:
            alert_repo.update_active_alert(
                db=db,
                alert=existing,
                observed_value=finding.observed_value,
                severity=severity,
                message=finding.message,
                timestamp=now_ts,
                timestamp_utc=now_iso,
                threshold_value=finding.threshold_value,
                evidence=finding.evidence,
            )
            return
        alert_repo.create_alert(
            db=db,
            alert_type=finding.alert_type,
            severity=severity,
            source=finding.source,
            message=finding.message,
            metric_name=finding.metric_name,
            observed_value=finding.observed_value,
            threshold_value=finding.threshold_value,
            timestamp=now_ts,
            timestamp_utc=now_iso,
            evidence=finding.evidence,
        )
        logger.info(f"Opened new {severity} alert: {finding.alert_type} on {finding.source}")

    def _apply_verdict(self, db: Session, verdict: Verdict, now_ts: float, now_iso: str) -> None:
        """Stores a decision that already took persistence and recovery into account."""
        if verdict.finding is not None:
            self._open_or_update(db, verdict.finding, now_ts, now_iso)
            return
        existing = alert_repo.get_active_alert(db, verdict.alert_type, verdict.source)
        if existing:
            alert_repo.resolve_alert(db, existing, now_ts, now_iso)
            logger.info(f"Resolved alert: {verdict.alert_type} on {verdict.source}")

    def _current_event(self, db: Session, finding: Finding, now_ts: float, now_iso: str):
        """The active alert this finding continues, if any.

        An alert last seen longer ago than the quiet period is a past event that
        was never closed, for example because the PC was off. It is closed here so
        the new sighting does not inherit its age.
        """
        existing = alert_repo.get_active_alert(db, finding.alert_type, finding.source)
        if existing and abs(now_ts - existing.last_seen_at) > settings.THREAT_CLEAR_SECONDS:
            alert_repo.resolve_alert(db, existing, now_ts, now_iso, keep_last_seen=True)
            return None
        return existing

    def _may_open(self, finding: Finding, now_ts: float) -> bool:
        """Counts new alerts per type and hour. Only sources a sender can invent are
        limited, not this PC itself or the shared alert."""
        if finding.source in (SEVERAL, "host"):
            return True
        recent = [ts for ts in self._threats_opened.get(finding.alert_type, []) if 0 <= now_ts - ts < 3600]
        allowed = len(recent) < MAX_NEW_THREAT_ALERTS_PER_HOUR
        self._threats_opened[finding.alert_type] = recent + [now_ts] if allowed else recent
        return allowed

    def apply_threat_report(self, report: ThreatReport, now_ts: Optional[float] = None) -> None:
        """Opens, updates, escalates and resolves threat indicators.

        An indicator resolves once it has not been seen for THREAT_CLEAR_SECONDS.
        Time when its telemetry was missing does not count as quiet, so losing
        packet capture cannot clear an alert by itself.
        """
        now_ts = now_ts if now_ts is not None else time.time()
        now_iso = datetime.fromtimestamp(now_ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        db = SessionLocal()
        try:
            seen = set()
            shared: Dict[str, List[Finding]] = {}
            current = []
            for finding in report.findings:
                existing = self._current_event(db, finding, now_ts, now_iso)
                if existing is None and not self._may_open(finding, now_ts):
                    shared.setdefault(finding.alert_type, []).append(finding)
                else:
                    current.append((finding, existing))
            for findings in shared.values():
                merged = merge(findings)
                current.append((merged, self._current_event(db, merged, now_ts, now_iso)))

            for finding, existing in current:
                seen.add((finding.alert_type, finding.source))
                # Whoever acknowledged the shared alert has not seen this source yet.
                if (existing and finding.source == SEVERAL and existing.status == "ACKNOWLEDGED"
                        and severity_rank(finding.severity) > severity_rank(existing.severity)):
                    existing.status = "OPEN"
                severity = finding.severity
                lasting = existing and now_ts - existing.opened_at >= settings.THREAT_ESCALATE_SECONDS
                if finding.escalates and lasting and severity_rank(severity) < severity_rank("WARNING"):
                    severity = "WARNING"
                self._open_or_update(db, finding, now_ts, now_iso, severity)

            for alert in alert_repo.list_active(db, THREAT_TYPES):
                if (alert.type, alert.source) in seen:
                    continue
                watched_since = report.watched_since(alert.type, alert.source)
                if watched_since is None:
                    if now_ts - alert.last_seen_at >= UNCHECKED_EXPIRES_SECONDS:
                        alert.message += ". Closed unchecked: its telemetry has been missing for a day"
                        alert_repo.resolve_alert(db, alert, now_ts, now_iso, keep_last_seen=True)
                    continue
                # After a clock set back the last sighting lies in the future and says
                # nothing, so quiet time counts from when watching resumed.
                last_seen = alert.last_seen_at if alert.last_seen_at <= now_ts else 0.0
                if now_ts - max(last_seen, watched_since) >= settings.THREAT_CLEAR_SECONDS:
                    alert_repo.resolve_alert(db, alert, now_ts, now_iso, keep_last_seen=True)
                    logger.info(f"Resolved alert: {alert.type} on {alert.source}")
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def get_summary(self, db: Optional[Session] = None) -> AlertSummary:
        """Returns the current active alert summary."""
        if db:
            return alert_repo.get_active_summary(db)
        return self._last_summary

alert_service = AlertService()
