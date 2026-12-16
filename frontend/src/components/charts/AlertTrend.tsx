import React, { useEffect, useState } from 'react';
import type { AlertDayCount } from '../../types/telemetry';
import { apiUrl } from '../../utils/api';
import { getAuthHeaders } from '../../utils/auth';
import { describeLoadError, readJsonOrThrow } from '../../utils/loadError';
import { SEVERITY_LABEL } from '../../utils/severity';
import type { SeverityLevel } from '../../utils/severity';

const DAYS = 7;
const REFRESH_MS = 60_000;

/** Bottom to top, so the most severe sits on the baseline where heights compare best. */
const STACK: { level: SeverityLevel; key: 'critical' | 'warning' | 'medium' | 'info' }[] = [
  { level: 'critical', key: 'critical' },
  { level: 'high', key: 'warning' },
  { level: 'medium', key: 'medium' },
  { level: 'low', key: 'info' },
];

const total = (d: AlertDayCount) => d.critical + d.warning + d.medium + d.info;

// Noon avoids the date shifting by a day when parsed as UTC.
const dayLabel = (date: string, isToday: boolean) =>
  isToday ? 'Today' : new Date(`${date}T12:00:00`).toLocaleDateString([], { weekday: 'short', day: 'numeric' });

const describeDay = (d: AlertDayCount) => {
  const parts = STACK.filter(s => d[s.key] > 0).map(s => `${d[s.key]} ${SEVERITY_LABEL[s.level].toLowerCase()}`);
  return parts.length ? parts.join(', ') : 'No alerts';
};

/** Alerts opened per day for the last week, stacked by severity. */
export const AlertTrend: React.FC = () => {
  const [days, setDays] = useState<AlertDayCount[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      try {
        const res = await fetch(apiUrl(`/api/alerts/trend?days=${DAYS}`), {
          headers: getAuthHeaders(),
          credentials: 'include',
        });
        const data = await readJsonOrThrow<{ items: AlertDayCount[] }>(res);
        if (cancelled) return;
        setDays(data.items);
        setProblem(null);
      } catch (e) {
        if (!cancelled) setProblem(describeLoadError(e, 'the alert history').title);
      }
    };
    void load();
    const timer = setInterval(load, REFRESH_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, []);

  const peak = Math.max(1, ...(days ?? []).map(total));
  const sum = (days ?? []).reduce((n, d) => n + total(d), 0);

  return (
    <section className="noc-card alert-trend" aria-labelledby="alert-trend-title">
      <div className="alert-trend__head">
        <h2 className="alert-trend__title" id="alert-trend-title">Alerts opened, last {DAYS} days</h2>
        {days && !problem && <span className="alert-trend__note mono">{sum} total</span>}
      </div>
      {problem ? (
        <p className="alert-trend__note">{problem}</p>
      ) : !days ? (
        <span className="noc-skeleton alert-trend__loading" role="status" aria-label="Loading alert history" />
      ) : (
        <ol className="alert-trend__days">
          {days.map((d, i) => (
            <li key={d.date} className="alert-trend__day" title={describeDay(d)}>
              <span className="alert-trend__count mono">{total(d)}</span>
              <span className="alert-trend__bar" aria-hidden="true">
                {STACK.filter(s => d[s.key] > 0).map(s => (
                  <span
                    key={s.key}
                    className={`alert-trend__part sev-${s.level}`}
                    style={{ height: `${(d[s.key] / peak) * 100}%` }}
                  />
                ))}
              </span>
              <span className="alert-trend__label">{dayLabel(d.date, i === days.length - 1)}</span>
              <span className="sr-only">{describeDay(d)}</span>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
};
