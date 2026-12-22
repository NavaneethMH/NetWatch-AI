import React, { useMemo } from 'react';
import { ArrowRight, ShieldAlert, ShieldCheck } from 'lucide-react';
import type { AlertItemData, AlertSummaryData } from '../../types/telemetry';
import { useApiData } from '../../hooks/useApiData';
import { pageHref } from '../../hooks/useHashRoute';
import { bySeverity, SEVERITY_LABEL, toSeverity } from '../../utils/severity';
import { formatWhen } from '../../utils/formatters';
import { SeverityBadge } from '../ui/SeverityBadge';

interface SecurityStatusProps {
  summary: AlertSummaryData | null;
  isOffline: boolean;
}

/**
 * Active alerts on the Overview. Kept apart from the health score: a possible
 * threat is shown here without changing the host and network score.
 */
export const SecurityStatus: React.FC<SecurityStatusProps> = ({ summary, isOffline }) => {
  const active = summary?.total_active ?? null;
  const open = useApiData<{ items: AlertItemData[] }>(active ? '/api/alerts?status=OPEN&limit=20' : null, 'alerts', 10_000);
  const acked = useApiData<{ items: AlertItemData[] }>(
    summary?.acknowledged_count ? '/api/alerts?status=ACKNOWLEDGED&limit=20' : null, 'alerts', 10_000,
  );
  const top = useMemo(
    () => [...new Map([...(open.data?.items ?? []), ...(acked.data?.items ?? [])].map(a => [a.id, a])).values()].sort(bySeverity).slice(0, 3),
    [open.data, acked.data],
  );

  const counts = summary
    ? ([
        ['critical', summary.critical_count],
        ['high', summary.warning_count],
        ['medium', summary.medium_count],
        ['low', summary.info_count],
      ] as const)
    : null;

  return (
    <section className={`noc-card sec-status${isOffline ? ' is-stale' : ''}`} aria-labelledby="sec-status-title">
      <div className="noc-card-header">
        <h2 className="noc-card-title" id="sec-status-title">
          {active ? <ShieldAlert size={14} aria-hidden="true" /> : <ShieldCheck size={14} aria-hidden="true" />}
          <span>Security status</span>
        </h2>
        <a className="noc-link" href={pageHref('alerts')}>
          All alerts <ArrowRight size={12} aria-hidden="true" />
        </a>
      </div>

      {summary === null ? (
        <p className="sec-status__lead">{isOffline ? 'Alert counts need live data.' : 'Waiting for alert counts.'}</p>
      ) : active === 0 ? (
        <p className="sec-status__lead tone-ok">No active alerts. Every rule is within its limit.</p>
      ) : (
        <>
          <p className="sec-status__lead">
            <span className="mono sec-status__count">{active}</span> active{' '}
            {active === 1 ? 'alert' : 'alerts'}: {summary.open_count} new, {summary.acknowledged_count} acknowledged.
            {isOffline && ' Last known counts.'}
          </p>
          <ul className="sec-status__counts" aria-label="Active alerts by severity">
            {counts!.map(([level, n]) => (
              <li key={level} className={`sev-${level}${n ? ' has-alerts' : ''}`}>
                <span className="sec-status__level">{SEVERITY_LABEL[level]}</span>
                <span className="mono sec-status__n">{n}</span>
              </li>
            ))}
          </ul>
          {top.length > 0 && (
            <ul className="sec-status__top" aria-label="Most severe active alerts">
              {top.map(a => (
                <li key={a.id} className={`sev-${toSeverity(a.severity)} sev-rail`}>
                  <SeverityBadge severity={a.severity} />
                  <span className="sec-status__title">{a.title}</span>
                  <span className="mono sec-status__source">{a.source}</span>
                  <span className="sec-status__when">
                    {a.status === 'ACKNOWLEDGED' ? 'Acknowledged · ' : ''}last seen {formatWhen(a.last_seen_at)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
      <p className="sec-status__note">Possible threats are unusual patterns to check, not confirmed attacks.</p>
    </section>
  );
};
