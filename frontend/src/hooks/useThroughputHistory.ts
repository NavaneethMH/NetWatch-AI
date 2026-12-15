import { useCallback, useEffect, useState } from 'react';
import type { TimeRangeOption } from '../components/charts/ThroughputChart';
import type { ChartDataPoint, TimeSeriesResponse } from '../types/telemetry';
import { apiUrl } from '../utils/api';
import { getAuthHeaders } from '../utils/auth';
import { describeLoadError, readJsonOrThrow } from '../utils/loadError';
import type { LoadError } from '../utils/loadError';

/** Keeps "last 5m" meaning the last five minutes while the page stays open. */
const REFRESH_MS = 30_000;

interface HistoryResult {
  range: TimeRangeOption;
  points: ChartDataPoint[];
  error: LoadError | null;
}

interface ThroughputHistory {
  points: ChartDataPoint[];
  isLoading: boolean;
  /** Set when the last load failed. `points` may still hold the previous load. */
  error: LoadError | null;
  retry: () => void;
}

const EMPTY: ChartDataPoint[] = [];

/**
 * One chart point per time bucket in the window. Buckets with no stored sample
 * become nulls, so the chart shows a gap instead of joining across it.
 */
function toChartPoints(series: TimeSeriesResponse): ChartDataPoint[] {
  const step = series.bucket_seconds;
  const byTime = new Map(series.points.map(p => [p.bucket_ts, p]));
  if (byTime.size === 0) return EMPTY;

  const points: ChartDataPoint[] = [];
  for (let ts = Math.floor(series.from_ts / step) * step; ts <= series.to_ts; ts += step) {
    const bucket = byTime.get(ts);
    points.push({
      time: new Date(ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }),
      timestamp: ts,
      download: bucket?.download_mbps ?? null,
      upload: bucket?.upload_mbps ?? null,
      status: bucket ? `${step} s average` : 'No data',
    });
  }
  return points;
}

/**
 * Stored throughput for the selected range, ending now. Does nothing for "LIVE".
 * Pass the stream's offline flag so data reloads once the connection or the
 * session comes back.
 */
export function useThroughputHistory(range: TimeRangeOption, isOffline: boolean): ThroughputHistory {
  const [result, setResult] = useState<HistoryResult | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (range === 'LIVE') return;
    let cancelled = false;

    const load = async () => {
      try {
        const res = await fetch(apiUrl(`/api/analytics/timeseries?range=${range}&metrics=network`), {
          headers: getAuthHeaders(),
          credentials: 'include',
        });
        const series = await readJsonOrThrow<TimeSeriesResponse>(res);
        if (!cancelled) setResult({ range, points: toChartPoints(series), error: null });
      } catch (err) {
        if (cancelled) return;
        const error = describeLoadError(err, 'throughput history');
        // Keep the last good points for this range; the chart says they are old.
        setResult(prev => ({ range, points: prev?.range === range ? prev.points : EMPTY, error }));
      }
    };

    void load();
    const timer = setInterval(() => void load(), REFRESH_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [range, isOffline, attempt]);

  const retry = useCallback(() => setAttempt(n => n + 1), []);

  // A result for another range is not this range's data.
  const current = range !== 'LIVE' && result?.range === range ? result : null;
  return {
    points: current?.points ?? EMPTY,
    isLoading: range !== 'LIVE' && current === null,
    error: current?.error ?? null,
    retry,
  };
}
