# -*- coding: utf-8 -*-
"""Phase 12: Historical Analytics & Reporting — Service Layer.

Provides:
  - get_coverage()         → per-table data availability summary
  - get_timeseries()       → downsampled multi-metric points
  - get_report()           → aggregated statistics for a time window

All queries run read-only against SQLite via raw SQL for performance;
SQLAlchemy ORM is intentionally bypassed here to support GROUP BY / percentile math.
"""
from __future__ import annotations

import math
import sqlite3
import time
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import HTTPException
from backend.database.session import engine
from backend.schemas.analytics import (
    AnalyticsCoverage,
    AnalyticsReport,
    MetricAggregate,
    TableCoverage,
    TimeSeriesPoint,
    TimeSeriesResponse,
)
from backend.core.config import settings


# ─── helpers ─────────────────────────────────────────────────────────────────

def _utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _human_span(seconds: float) -> str:
    if seconds < 120:
        return f"{int(seconds)}s"
    if seconds < 7200:
        return f"{seconds / 60:.1f}m"
    if seconds < 172800:
        return f"{seconds / 3600:.1f}h"
    return f"{seconds / 86400:.1f}d"


def _in_window(table: str) -> str:
    """Condition for rows between :start and :end, as one sequential read.

    Rows are stored in the order they were sampled, so the window is one block of
    IDs. Reading that block is several times faster than looking up each row
    through the time index, which the "+" stops SQLite from choosing.
    """
    edges = f"FROM {table} WHERE timestamp >= :start AND timestamp <= :end"
    return (
        f"id BETWEEN (SELECT MIN(id) {edges}) AND (SELECT MAX(id) {edges}) "
        "AND +timestamp >= :start AND +timestamp <= :end"
    )


def _aggregate(conn: sqlite3.Connection, table: str, column: str, where: str, params: dict) -> MetricAggregate:
    """Min, max, average and 95th percentile of one column, computed inside SQLite.

    ``table``, ``column`` and ``where`` are constants from this module, never input.
    """
    where = f"{where} AND {column} IS NOT NULL"
    count, low, high, avg = conn.execute(
        f"SELECT COUNT(*), MIN({column}), MAX({column}), AVG({column}) FROM {table} WHERE {where}",  # nosec
        params,
    ).fetchone()
    if not count:
        return MetricAggregate(sample_count=0)
    # Interpolate between the two values around the 95% position.
    position = 0.95 * (count - 1)
    below = int(position)
    above = min(below + 1, count - 1)
    # Counted from the largest value: SQLite then keeps 5% of the rows while sorting, not 95%.
    top_down = [row[0] for row in conn.execute(
        f"SELECT {column} FROM {table} WHERE {where} ORDER BY {column} DESC LIMIT 2 OFFSET :skip",  # nosec
        {**params, "skip": count - 1 - above},
    )]
    p95 = top_down[-1] + (position - below) * (top_down[0] - top_down[-1])
    return MetricAggregate(
        min=round(low, 4), max=round(high, 4), avg=round(avg, 4), p95=round(p95, 4), sample_count=count,
    )


def _raw_conn() -> sqlite3.Connection:
    """Open a direct SQLite connection that refuses writes, bypassing SQLAlchemy.

    The retention and coverage queries use SQLite-specific pragmas. Refuse to run
    against a different backend instead of silently issuing invalid SQL.
    """
    if engine.url.get_backend_name() != "sqlite":
        raise RuntimeError(
            "Retention analytics currently require SQLite. "
            f"Configured backend: {engine.url.get_backend_name()}."
        )
    db_path = engine.url.database
    if not db_path:
        db_url: str = str(engine.url)
        db_path = db_url.replace("sqlite:///", "").replace("sqlite://", "")
    conn = sqlite3.connect(db_path, check_same_thread=False, timeout=10.0)
    conn.execute("PRAGMA query_only = ON")
    conn.row_factory = sqlite3.Row
    return conn


# ─── Retention lookup ────────────────────────────────────────────────────────

# Whitelist of allowed table names — prevents SQL injection via table interpolation.
_ALLOWED_TABLES: frozenset[str] = frozenset({
    "system_metrics",
    "network_metrics",
    "interface_metrics",
    "latency_metrics",
    "protocol_metrics",
    "alerts",
    "devices",
})

_TELEMETRY_RETENTION_SECONDS = settings.TELEMETRY_RETENTION_DAYS * 86400

# What the storage worker's cleanup job really enforces. None means rows are kept
# forever: the cleanup deliberately leaves alerts and devices alone.
_RETENTION_MAP: dict[str, Optional[int]] = {
    "system_metrics":    _TELEMETRY_RETENTION_SECONDS,
    "network_metrics":   _TELEMETRY_RETENTION_SECONDS,
    "interface_metrics": _TELEMETRY_RETENTION_SECONDS,
    "latency_metrics":   _TELEMETRY_RETENTION_SECONDS,
    "protocol_metrics":  _TELEMETRY_RETENTION_SECONDS,
    "alerts":            None,
    "devices":           None,
}

# (oldest, newest) time columns for tables that have no ``timestamp`` column.
_TIME_COLUMNS: dict[str, tuple[str, str]] = {
    "alerts":  ("opened_at", "opened_at"),
    "devices": ("first_seen", "last_seen"),
}

# Sanity check: ensure all retention-map keys are in the allowlist at import time.
for _tbl in _RETENTION_MAP:
    if _tbl not in _ALLOWED_TABLES:
        raise ValueError(f"Disallowed table name in _RETENTION_MAP: {_tbl}")


# ─── Public API ──────────────────────────────────────────────────────────────

def get_coverage() -> AnalyticsCoverage:
    """Return per-table row counts, time ranges, and retention config."""
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    tables_out: list[TableCoverage] = []

    conn = _raw_conn()
    try:
        cur = conn.cursor()
        for table, retention in _RETENTION_MAP.items():
            # Guard against SQL injection via table name (defense in depth).
            if table not in _ALLOWED_TABLES:
                raise ValueError(f"Disallowed table name: {table}")
            first_col, last_col = _TIME_COLUMNS.get(table, ("timestamp", "timestamp"))
            try:
                cur.execute(
                    f"SELECT COUNT(*), MIN({first_col}), MAX({last_col}) FROM {table}"  # nosec: table validated against _ALLOWED_TABLES; columns are constants
                )
                row = cur.fetchone()
                count = row[0] or 0
                oldest = row[1]
                newest = row[2]
                span = (newest - oldest) if (oldest and newest) else None
                tables_out.append(
                    TableCoverage(
                        table=table,
                        row_count=count,
                        oldest_ts=oldest,
                        newest_ts=newest,
                        oldest_utc=_utc(oldest) if oldest else None,
                        newest_utc=_utc(newest) if newest else None,
                        span_seconds=round(span, 1) if span else None,
                        span_human=_human_span(span) if span else None,
                        retention_seconds=retention,
                        retention_human=_human_span(retention) if retention else "unlimited",
                    )
                )
            except sqlite3.OperationalError as exc:
                # Only a table that does not exist yet (fresh install) is empty.
                # Anything else is a real fault and must not be shown as 0 rows.
                if "no such table" not in str(exc):
                    raise
                tables_out.append(TableCoverage(table=table, row_count=0))
    finally:
        conn.close()

    return AnalyticsCoverage(generated_at_utc=now_utc, tables=tables_out)


# ─── Time-series ─────────────────────────────────────────────────────────────

_DEFAULT_BUCKET_SECONDS: dict[str, int] = {
    "5m":   10,
    "15m":  30,
    "1h":   60,
    "6h":   300,
    "24h":  900,
    "7d":   3600,
    "all":  3600,
}


def _resolve_window(range_key: str, from_ts: Optional[float], to_ts: Optional[float]):
    now = time.time()
    _map = {
        "5m": 300, "15m": 900, "1h": 3600,
        "6h": 21600, "24h": 86400, "7d": 604800,
    }
    if from_ts is not None and to_ts is not None:
        return from_ts, to_ts
    if from_ts is not None:
        # Custom start with an implicit end of "now".
        return from_ts, now
    if to_ts is not None:
        # Custom end with the preset range span preceding it.
        span = _map.get(range_key, 86400)
        return max(0.0, to_ts - span), to_ts
    if range_key == "all":
        # Check actual oldest record across all telemetry tables in db or default to retention policy
        retention_days = getattr(settings, "TELEMETRY_RETENTION_DAYS", 7)
        max_span = max(retention_days * 86400, 7 * 86400)
        try:
            conn = _raw_conn()
            cur = conn.cursor()
            cur.execute("""
                SELECT MIN(min_ts) FROM (
                    SELECT MIN(timestamp) as min_ts FROM network_metrics
                    UNION ALL
                    SELECT MIN(timestamp) as min_ts FROM protocol_metrics
                    UNION ALL
                    SELECT MIN(timestamp) as min_ts FROM system_metrics
                ) WHERE min_ts IS NOT NULL AND min_ts > 0
            """)
            row = cur.fetchone()
            oldest = row[0] if row else None
            conn.close()
            if oldest and oldest > 0:
                # Never widen beyond the global cap, even if retention is huge.
                return max(float(oldest), now - _MAX_WINDOW_SECONDS), now
        except Exception:
            pass
        max_span = min(max_span, _MAX_WINDOW_SECONDS)
        return now - max_span, now
    span = _map.get(range_key, 86400)
    return now - span, now


# Hard upper bound on any explicit query window. Prevents a caller from
# requesting a multi-decade range that would force a full-table scan.
_MAX_WINDOW_SECONDS = 366 * 24 * 3600  # one year


def _validate_window_args(
    from_ts: Optional[float], to_ts: Optional[float]
) -> tuple[Optional[float], Optional[float]]:
    """Coerce and sanity-check caller-supplied timestamps.

    Rejects non-numeric, non-finite (NaN/Inf) and negative values. Future
    timestamps are allowed on purpose: querying an empty future window is a
    legitimate way to prove that no data is fabricated.
    """

    def _coerce(value, label):
        if value is None:
            return None
        try:
            value = float(value)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"{label} must be a number.")
        if not math.isfinite(value) or value < 0:
            raise HTTPException(status_code=400, detail=f"{label} is out of valid range.")
        return value

    from_ts = _coerce(from_ts, "from_ts")
    to_ts = _coerce(to_ts, "to_ts")
    if from_ts is not None and to_ts is not None and from_ts > to_ts:
        raise HTTPException(status_code=400, detail="from_ts must be <= to_ts.")
    return from_ts, to_ts


def _resolve_and_guard_window(
    range_key: str, from_ts: Optional[float], to_ts: Optional[float]
) -> tuple[float, float]:
    start, end = _resolve_window(range_key, from_ts, to_ts)
    if end <= start:
        raise HTTPException(status_code=400, detail="Invalid time window: end must be after start.")
    if end - start > _MAX_WINDOW_SECONDS:
        raise HTTPException(
            status_code=400,
            detail=f"Requested window exceeds the maximum of {_MAX_WINDOW_SECONDS} seconds.",
        )
    return start, end


_LIVE = " AND status = 'LIVE'"

# Metric family -> (table, extra condition, {output field: SQL aggregate}).
_TIMESERIES: dict[str, tuple[str, str, dict[str, str]]] = {
    "network": ("network_metrics", _LIVE, {
        "download_mbps": "AVG(download_mbps)",
        "upload_mbps": "AVG(upload_mbps)",
    }),
    "system": ("system_metrics", "", {
        "cpu_percent": "AVG(cpu_percent)",
        "memory_percent": "AVG(memory_percent)",
    }),
    "latency": ("latency_metrics", "", {
        "latency_avg_ms": "AVG(latency_avg_ms)",
        "latency_min_ms": "AVG(latency_min_ms)",
        "latency_max_ms": "AVG(latency_max_ms)",
        "packet_loss_percent": "AVG(packet_loss_percent)",
    }),
    "protocol": ("protocol_metrics", _LIVE, {
        "pps": "AVG(packets_per_second)",
        **{name: f"SUM({name})" for name in (
            "total_packets", "tcp_packets", "udp_packets", "icmp_packets",
            "dns_packets", "ipv4_packets", "ipv6_packets",
        )},
    }),
}


def get_timeseries(
    range_key: str = "1h",
    from_ts: Optional[float] = None,
    to_ts: Optional[float] = None,
    bucket_seconds: Optional[int] = None,
    metrics: Optional[List[str]] = None,
) -> TimeSeriesResponse:
    """Return downsampled multi-metric time-series for the requested window."""
    # ─── Input validation (DoS protection) ───────────────────────────────────
    # bucket_seconds: must be positive, capped to prevent excessive buckets
    if bucket_seconds is not None:
        try:
            bucket_seconds = int(bucket_seconds)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="bucket_seconds must be an integer.")
        if bucket_seconds < 10:
            raise HTTPException(status_code=400, detail="bucket_seconds must be >= 10.")
        if bucket_seconds > 86400:
            bucket_seconds = 86400

    from_ts, to_ts = _validate_window_args(from_ts, to_ts)
    start, end = _resolve_and_guard_window(range_key, from_ts, to_ts)
    window_span = end - start

    if bucket_seconds is None:
        bucket_seconds = _DEFAULT_BUCKET_SECONDS.get(range_key, 60)
        # Auto-scale: aim for ~120 buckets max
        ideal = max(10, int(window_span / 120))
        bucket_seconds = max(bucket_seconds, ideal)
    else:
        # Even an explicit bucket must not explode the response/working set.
        # Keep the floor at 10s so the earlier minimum is never undercut.
        bucket_seconds = max(bucket_seconds, int(window_span / 2000), 10)

    want = set(metrics) if metrics else {"network", "system", "latency", "protocol"}
    allowed_metrics = {"network", "system", "latency", "protocol"}
    invalid = want - allowed_metrics
    if invalid:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid metrics: {sorted(invalid)}. Allowed: {sorted(allowed_metrics)}",
        )

    buckets: dict[int, dict] = {}
    conn = _raw_conn()
    try:
        for metric in want:
            table, condition, columns = _TIMESERIES[metric]
            selected = ", ".join(f"{expression} AS {name}" for name, expression in columns.items())
            # Grouping in SQLite keeps a week of samples out of Python, where it
            # would hold up the live collectors. Names are constants, never input.
            rows = conn.execute(
                f"SELECT CAST(timestamp / :bucket AS INTEGER) * :bucket AS bucket, {selected} "  # nosec
                f"FROM {table} WHERE {_in_window(table)}{condition} GROUP BY 1",
                {"bucket": bucket_seconds, "start": start, "end": end},
            )
            for row in rows:
                values = buckets.setdefault(row["bucket"], {})
                for name in columns:
                    value = row[name]
                    values[name] = round(value, 4) if isinstance(value, float) else value
    finally:
        conn.close()

    points = [
        TimeSeriesPoint(bucket_ts=float(ts), bucket_utc=_utc(float(ts)), **buckets[ts])
        for ts in sorted(buckets)
    ]

    active_metrics = list(want)
    return TimeSeriesResponse(
        from_ts=start,
        to_ts=end,
        from_utc=_utc(start),
        to_utc=_utc(end),
        bucket_seconds=bucket_seconds,
        point_count=len(points),
        metrics=active_metrics,
        points=points,
    )


# ─── Aggregate Report ────────────────────────────────────────────────────────

def get_report(
    range_key: str = "24h",
    from_ts: Optional[float] = None,
    to_ts: Optional[float] = None,
) -> AnalyticsReport:
    """Return aggregated stats for the selected window."""
    # ─── Input validation (DoS protection) ───────────────────────────────────
    from_ts, to_ts = _validate_window_args(from_ts, to_ts)
    start, end = _resolve_and_guard_window(range_key, from_ts, to_ts)
    window_span = end - start

    conn = _raw_conn()
    try:
        metrics = {
            field: _aggregate(
                conn, table, column, _in_window(table) + condition, {"start": start, "end": end}
            )
            for field, table, column, condition in (
                ("download_mbps", "network_metrics", "download_mbps", _LIVE),
                ("upload_mbps", "network_metrics", "upload_mbps", _LIVE),
                ("cpu_percent", "system_metrics", "cpu_percent", ""),
                ("memory_percent", "system_metrics", "memory_percent", ""),
                ("latency_avg_ms", "latency_metrics", "latency_avg_ms", ""),
                ("packet_loss_percent", "latency_metrics", "packet_loss_percent", ""),
                ("pps", "protocol_metrics", "packets_per_second", _LIVE),
            )
        }

        # Protocol
        cur = conn.execute(
            f"""
            SELECT SUM(total_packets) as total_p,
                   SUM(tcp_packets) as tcp_p,
                   SUM(udp_packets) as udp_p,
                   SUM(icmp_packets) as icmp_p,
                   SUM(dns_packets) as dns_p,
                   SUM(ipv4_packets) as ipv4_p,
                   SUM(ipv6_packets) as ipv6_p
            FROM protocol_metrics
            WHERE {_in_window("protocol_metrics")}{_LIVE}
            """,  # nosec: constants only
            {"start": start, "end": end},
        )
        proto_agg = cur.fetchone()

        total_p = int(proto_agg["total_p"] or 0)
        tcp_p = int(proto_agg["tcp_p"] or 0)
        udp_p = int(proto_agg["udp_p"] or 0)
        icmp_p = int(proto_agg["icmp_p"] or 0)
        dns_p = int(proto_agg["dns_p"] or 0)
        ipv4_p = int(proto_agg["ipv4_p"] or 0)
        ipv6_p = int(proto_agg["ipv6_p"] or 0)

        def _pct(num, denom):
            return round(100 * num / denom, 2) if denom else None

        # Alerts
        cur = conn.execute(
            "SELECT COUNT(*) as cnt, severity FROM alerts "
            "WHERE opened_at >= ? AND opened_at <= ? GROUP BY severity",
            (start, end),
        )
        alert_counts = {r["severity"]: r["cnt"] for r in cur.fetchall()}
        total_alerts = sum(alert_counts.values())

    finally:
        conn.close()

    return AnalyticsReport(
        from_ts=start,
        to_ts=end,
        from_utc=_utc(start),
        to_utc=_utc(end),
        window_seconds=window_span,
        window_human=_human_span(window_span),
        **metrics,
        total_packets=total_p,
        tcp_share_pct=_pct(tcp_p, total_p),
        udp_share_pct=_pct(udp_p, total_p),
        icmp_share_pct=_pct(icmp_p, total_p),
        dns_share_pct=_pct(dns_p, total_p),
        ipv4_share_pct=_pct(ipv4_p, total_p),
        ipv6_share_pct=_pct(ipv6_p, total_p),
        total_alerts=total_alerts,
        critical_alerts=alert_counts.get("CRITICAL", 0),
        warning_alerts=alert_counts.get("WARNING", 0),
        medium_alerts=alert_counts.get("MEDIUM", 0),
        info_alerts=alert_counts.get("INFO", 0),
    )


# ─── Singleton ───────────────────────────────────────────────────────────────
analytics_service = type("_AnalyticsService", (), {
    "get_coverage": staticmethod(get_coverage),
    "get_timeseries": staticmethod(get_timeseries),
    "get_report": staticmethod(get_report),
})()
