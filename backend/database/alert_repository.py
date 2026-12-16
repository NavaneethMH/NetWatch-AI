"""Alert Repository (Phase 8)
Data access layer for Alert persistence, deduplication, acknowledgement, and querying.
"""
from datetime import datetime, timedelta
from typing import Dict, Iterable, Optional, List, Tuple
import json
import uuid
from sqlalchemy.orm import Session
from sqlalchemy import desc
from backend.database.models import AlertModel
from backend.detection.findings import severity_rank
from backend.schemas.alert import AlertSummary

ACTIVE_STATUSES = ["OPEN", "ACKNOWLEDGED"]

Evidence = Iterable[Tuple[str, str]]


def dump_evidence(evidence: Evidence) -> Optional[str]:
    """Serialize (label, value) pairs for storage; None when there are none."""
    items = [{"label": label, "value": value} for label, value in evidence]
    return json.dumps(items) if items else None


def load_evidence(stored: Optional[str]) -> List[Dict[str, str]]:
    """Read stored evidence. Unreadable evidence must not hide the alert itself."""
    try:
        return json.loads(stored) if stored else []
    except ValueError:
        return []


class AlertRepository:
    @staticmethod
    def get_active_alert(db: Session, alert_type: str, source: str) -> Optional[AlertModel]:
        """Finds an existing OPEN or ACKNOWLEDGED alert for the given type and source."""
        return db.query(AlertModel).filter(
            AlertModel.type == alert_type,
            AlertModel.source == source,
            AlertModel.status.in_(["OPEN", "ACKNOWLEDGED"])
        ).first()

    @staticmethod
    def create_alert(
        db: Session,
        alert_type: str,
        severity: str,
        source: str,
        message: str,
        metric_name: str,
        observed_value: Optional[float],
        threshold_value: Optional[float],
        timestamp: float,
        timestamp_utc: str,
        evidence: Evidence = (),
    ) -> AlertModel:
        """Inserts a new OPEN alert."""
        alert = AlertModel(
            alert_id=str(uuid.uuid4()),
            type=alert_type,
            severity=severity,
            status="OPEN",
            source=source,
            message=message,
            metric_name=metric_name,
            observed_value=observed_value,
            threshold_value=threshold_value,
            evidence=dump_evidence(evidence),
            opened_at=timestamp,
            opened_at_utc=timestamp_utc,
            last_seen_at=timestamp,
            last_seen_at_utc=timestamp_utc,
            occurrence_count=1
        )
        db.add(alert)
        db.commit()
        db.refresh(alert)
        return alert

    @staticmethod
    def update_active_alert(
        db: Session,
        alert: AlertModel,
        observed_value: Optional[float],
        severity: str,
        message: str,
        timestamp: float,
        timestamp_utc: str,
        threshold_value: Optional[float] = None,
        evidence: Evidence = (),
    ) -> AlertModel:
        """Updates an existing active alert: increments occurrence_count, updates last_seen_at and observed_value,
        and escalates severity if higher. Severity never drops while an alert is active.
        """
        alert.occurrence_count += 1
        alert.last_seen_at = timestamp
        alert.last_seen_at_utc = timestamp_utc
        alert.observed_value = observed_value
        alert.message = message
        if threshold_value is not None:
            alert.threshold_value = threshold_value
        stored = dump_evidence(evidence)
        if stored is not None:
            alert.evidence = stored
        if severity_rank(severity) > severity_rank(alert.severity):
            alert.severity = severity
        db.commit()
        db.refresh(alert)
        return alert

    @staticmethod
    def resolve_alert(
        db: Session,
        alert: AlertModel,
        timestamp: float,
        timestamp_utc: str,
        keep_last_seen: bool = False,
    ) -> AlertModel:
        """Marks an alert as RESOLVED. ``keep_last_seen`` suits alerts that clear
        after a quiet period, where the last sighting was well before now."""
        alert.status = "RESOLVED"
        alert.resolved_at = timestamp
        alert.resolved_at_utc = timestamp_utc
        if not keep_last_seen:
            alert.last_seen_at = timestamp
            alert.last_seen_at_utc = timestamp_utc
        db.commit()
        db.refresh(alert)
        return alert

    @staticmethod
    def acknowledge_alert(db: Session, identifier: str, timestamp: float, timestamp_utc: str) -> Optional[AlertModel]:
        """Marks an alert as ACKNOWLEDGED. Acknowledgement indicates user awareness; does NOT resolve the underlying condition."""
        query = db.query(AlertModel)
        if identifier.isdigit():
            alert = query.filter(AlertModel.id == int(identifier)).first()
        else:
            alert = query.filter(AlertModel.alert_id == identifier).first()

        if not alert:
            return None

        # Only transition if currently OPEN
        if alert.status == "OPEN":
            alert.status = "ACKNOWLEDGED"
            alert.acknowledged_at = timestamp
            alert.acknowledged_at_utc = timestamp_utc
            db.commit()
            db.refresh(alert)
        return alert

    @staticmethod
    def get_alert_by_id(db: Session, identifier: str) -> Optional[AlertModel]:
        """Fetches an alert by numeric id or UUID alert_id."""
        query = db.query(AlertModel)
        if identifier.isdigit():
            return query.filter(AlertModel.id == int(identifier)).first()
        return query.filter(AlertModel.alert_id == identifier).first()

    @staticmethod
    def list_alerts(
        db: Session,
        status: Optional[str] = None,
        severity: Optional[str] = None,
        alert_type: Optional[str] = None,
        limit: int = 100,
        alert_types: Optional[Iterable[str]] = None,
    ) -> List[AlertModel]:
        """Lists alerts with optional filters ordered by opened_at descending."""
        query = db.query(AlertModel)
        if alert_types is not None:
            query = query.filter(AlertModel.type.in_(list(alert_types)))
        if status:
            query = query.filter(AlertModel.status == status.upper())
        if severity:
            query = query.filter(AlertModel.severity == severity.upper())
        if alert_type:
            query = query.filter(AlertModel.type == alert_type.upper())

        bounded_limit = min(1000, max(1, limit))
        return query.order_by(desc(AlertModel.opened_at)).limit(bounded_limit).all()

    @staticmethod
    def list_active(db: Session, alert_types: Iterable[str]) -> List[AlertModel]:
        """Active alerts of the given types."""
        return db.query(AlertModel).filter(
            AlertModel.status.in_(ACTIVE_STATUSES),
            AlertModel.type.in_(list(alert_types)),
        ).all()

    @staticmethod
    def daily_counts(db: Session, days: int, now: Optional[datetime] = None) -> List[Dict]:
        """Alerts opened per day and severity, oldest first, quiet days included.

        Days follow this machine's clock, which is also the dashboard's host.
        """
        today = (now or datetime.now()).date()
        first = today - timedelta(days=days - 1)
        counts = {
            (first + timedelta(days=n)).isoformat(): {"CRITICAL": 0, "WARNING": 0, "MEDIUM": 0, "INFO": 0}
            for n in range(days)
        }
        start = datetime.combine(first, datetime.min.time()).timestamp()
        rows = db.query(AlertModel.opened_at, AlertModel.severity).filter(AlertModel.opened_at >= start)
        for opened_at, severity in rows:
            day = counts.get(datetime.fromtimestamp(opened_at).date().isoformat())
            if day is not None and severity in day:
                day[severity] += 1
        return [{"date": date, **by_severity} for date, by_severity in counts.items()]

    @staticmethod
    def get_active_summary(db: Session) -> AlertSummary:
        """Returns counts of active (OPEN + ACKNOWLEDGED) alerts."""
        active_alerts = db.query(AlertModel).filter(AlertModel.status.in_(["OPEN", "ACKNOWLEDGED"])).all()
        open_count = sum(1 for a in active_alerts if a.status == "OPEN")
        ack_count = sum(1 for a in active_alerts if a.status == "ACKNOWLEDGED")
        crit_count = sum(1 for a in active_alerts if a.severity == "CRITICAL")
        warn_count = sum(1 for a in active_alerts if a.severity == "WARNING")
        info_count = sum(1 for a in active_alerts if a.severity == "INFO")

        return AlertSummary(
            total_active=len(active_alerts),
            open_count=open_count,
            acknowledged_count=ack_count,
            critical_count=crit_count,
            warning_count=warn_count,
            medium_count=sum(1 for a in active_alerts if a.severity == "MEDIUM"),
            info_count=info_count
        )

alert_repo = AlertRepository()
