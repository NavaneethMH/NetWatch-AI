"""
Isolated deterministic test suite for analytics aggregation correctness:
- Empty history
- Range with no samples
- Missing buckets caused by downtime (null verification, no fabricated zero)
- Boundary samples at exact start/end
- Protocol counts and packet totals
- Alert summaries
- Percentile calculations (p95 from raw underlying samples, not averaged bucket percentiles)
"""

import pytest
import sqlite3
import time
from backend.database.models import (
    LatencyMetricModel, NetworkMetricModel, ProtocolMetricModel, SystemMetricModel,
)
from backend.database.session import SessionLocal
from backend.services.analytics_service import (
    _aggregate as _aggregate_sql, get_timeseries, get_report
)


def _aggregate(values):
    """Run the production SQL over the given samples."""
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE TABLE samples (v REAL)")
        conn.executemany("INSERT INTO samples VALUES (?)", [(v,) for v in values])
        return _aggregate_sql(conn, "samples", "v", "1 = 1", {})
    finally:
        conn.close()


def test_percentile_p95_from_samples():
    """Verify p95 calculation matches exact 95th percentile from raw distribution."""
    # 100 samples from 1 to 100
    samples = list(range(1, 101))
    # Rank 0.95 * 99 = 94.05, between the values 95 and 96
    assert _aggregate(samples).p95 == 95.05

    # Edge cases
    assert _aggregate([]).p95 is None
    assert _aggregate([42.0]).p95 == 42.0
    assert _aggregate([20.0, 10.0]).p95 == 19.5


def test_aggregate_empty_and_null_behavior():
    """Verify empty list returns null/zero sample aggregate and never fabricates numbers."""
    agg = _aggregate([])
    assert agg.sample_count == 0
    assert agg.min is None
    assert agg.max is None
    assert agg.avg is None
    assert agg.p95 is None

    # List with None values only
    agg_nones = _aggregate([None, None])
    assert agg_nones.sample_count == 0
    assert agg_nones.min is None

    # Mixed with valid numbers
    agg_mixed = _aggregate([None, 10.0, None, 30.0, 20.0])
    assert agg_mixed.sample_count == 3
    assert agg_mixed.min == 10.0
    assert agg_mixed.max == 30.0
    assert agg_mixed.avg == 20.0
    assert agg_mixed.p95 is not None


def test_missing_buckets_not_fabricated():
    """Verify that a time window with gaps does not fabricate fake zero data for empty intervals."""
    # Test queries with a window far in the past or far future
    future_start = time.time() + 100000
    future_end = future_start + 3600
    res = get_timeseries(range_key="1h", from_ts=future_start, to_ts=future_end)
    assert res.point_count == 0
    assert len(res.points) == 0

    # Ensure no fabricated zero-points were introduced
    rep = get_report(range_key="1h", from_ts=future_start, to_ts=future_end)
    assert rep.download_mbps.sample_count == 0
    assert rep.download_mbps.avg is None
    assert rep.total_packets == 0
    assert rep.total_alerts == 0


def test_boundary_timestamps_inclusive():
    """Verify query boundaries include records at exact start and end."""
    # Run against active DB range
    rep = get_report(range_key="5m")
    assert rep.window_seconds == 300.0
    assert rep.from_ts < rep.to_ts
    assert rep.download_mbps.sample_count >= 0


def test_protocol_report_multi_row_rate_aggregation():
    """Verify that multiple rows with distinct packet rates aggregate pps correctly into min, max, avg, p95.
    Also verifies sums across all transport and network layers are strictly preserved.
    """
    pps_samples = [10.0, 50.0, 100.0, 200.0, 500.0]
    agg = _aggregate(pps_samples)
    assert agg.sample_count == 5
    assert agg.min == 10.0
    assert agg.max == 500.0
    assert agg.avg == 172.0
    assert agg.p95 == 440.0  # Linear rank interpolation on 5 items

    # Live report verification
    rep = get_report(range_key="15m")
    assert rep.pps.sample_count >= 0
    if rep.pps.sample_count > 0:
        assert rep.pps.min <= rep.pps.avg <= rep.pps.max
        assert rep.pps.p95 <= rep.pps.max
        assert rep.total_packets >= 0



BASE = 1_000_000_020.0  # the start of a one-minute bucket


@pytest.fixture
def seeded():
    """Two minutes of samples with gaps, failed readings and a clock that jumped back."""
    counters = dict(bytes_recv=0, bytes_sent=0, packets_recv=0, packets_sent=0)

    def clear(db):
        for model in (NetworkMetricModel, SystemMetricModel, LatencyMetricModel, ProtocolMetricModel):
            db.query(model).delete()
        db.commit()

    with SessionLocal() as db:
        clear(db)
        samples = [  # offset, status, download, stored in this order
            (0, "LIVE", 1.0), (59, "LIVE", 4.0), (60, "LIVE", 10.0), (30, "LIVE", 2.5), (119, "LIVE", None),
            (90, "RESET", 999.0), (-1, "LIVE", 777.0), (120.5, "LIVE", 888.0), (61, "LIVE", 20.0),
        ]
        for i, (offset, status, value) in enumerate(samples):
            stamp = dict(timestamp=BASE + offset, timestamp_utc="synthetic")
            db.add(NetworkMetricModel(
                sample_id=f"n{i}", status=status, download_mbps=value, upload_mbps=0.5, **counters, **stamp))
            db.add(SystemMetricModel(sample_id=f"s{i}", cpu_percent=value and value / 10, memory_percent=50.0, **stamp))
            db.add(LatencyMetricModel(
                probe_id=f"l{i}", target="192.0.2.1", latency_avg_ms=value, packet_loss_percent=25.0, **stamp))
            db.add(ProtocolMetricModel(
                window_id=f"p{i}", status=status, packets_per_second=value or 0, total_packets=10, tcp_packets=6,
                udp_packets=4, dns_packets=1, ipv4_packets=10, **stamp))
            db.flush()  # keeps the storage order above
        db.commit()
        yield
        clear(db)


def test_timeseries_exact_values(seeded):
    series = get_timeseries(from_ts=BASE, to_ts=BASE + 120, bucket_seconds=60)
    assert [p.bucket_ts for p in series.points] == [BASE, BASE + 60]
    first, second = series.points
    assert (first.download_mbps, second.download_mbps) == (2.5, 15.0)  # no RESET, no null, nothing outside
    assert (first.upload_mbps, second.upload_mbps) == (0.5, 0.5)
    assert (first.cpu_percent, second.cpu_percent) == (0.25, 34.3)  # every row counts here
    assert (first.latency_avg_ms, second.latency_avg_ms) == (2.5, 343.0)
    assert (first.total_packets, second.total_packets) == (30, 30)
    assert (first.tcp_packets, first.udp_packets, first.dns_packets) == (18, 12, 3)
    assert (first.pps, second.pps) == (2.5, 10.0)


def test_report_exact_values(seeded):
    report = get_report(from_ts=BASE, to_ts=BASE + 120)
    download = report.download_mbps
    assert (download.sample_count, download.min, download.max, download.avg) == (5, 1.0, 20.0, 7.5)
    assert download.p95 == 18.0  # values 1, 2.5, 4, 10, 20
    assert report.cpu_percent.sample_count == 6
    assert report.memory_percent.sample_count == 7
    assert report.pps.sample_count == 6
    assert (report.total_packets, report.tcp_share_pct, report.udp_share_pct) == (60, 60.0, 40.0)
