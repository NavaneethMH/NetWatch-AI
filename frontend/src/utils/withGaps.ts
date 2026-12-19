import type { TimeSeriesPoint, TimeSeriesResponse } from '../types/telemetry';

/** Adds an empty point for each bucket without samples, so charts show downtime as a gap. */
export function withGaps(series: TimeSeriesResponse): Partial<TimeSeriesPoint>[] {
  const step = series.bucket_seconds;
  const points: Partial<TimeSeriesPoint>[] = [];
  series.points.forEach((point, i) => {
    const previous = series.points[i - 1];
    // One empty point is enough to break the line, however long the pause was.
    if (previous && point.bucket_ts - previous.bucket_ts > step) points.push({ bucket_ts: previous.bucket_ts + step });
    points.push(point);
  });
  return points;
}
