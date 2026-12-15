import React, { useState, useEffect, useCallback } from 'react';
import { Bell, CheckCircle2, Eye, Check, KeyRound, RefreshCw, SearchX, AlertCircle } from 'lucide-react';
import type { AlertItemData, AlertSummaryData } from '../types/telemetry';
import { getAuthHeaders } from '../utils/auth';
import { apiUrl } from '../utils/api';
import { describeLoadError, readJsonOrThrow } from '../utils/loadError';
import type { LoadError } from '../utils/loadError';
import { SEVERITY_BACKEND, SEVERITY_LABEL, toSeverity } from '../utils/severity';
import type { SeverityLevel } from '../utils/severity';
import { PageHeader } from '../components/ui/PageHeader';
import { SeverityBadge } from '../components/ui/SeverityBadge';
import { SlideOver } from '../components/ui/SlideOver';
import { StateMessage } from '../components/ui/StateMessage';
import { Tooltip } from '../components/ui/Tooltip';

interface AlertsPageProps {
  alertsSummary: AlertSummaryData | null;
  onOpenAuth: () => void;
}

type StatusFilter = 'ALL' | 'OPEN' | 'ACKNOWLEDGED' | 'RESOLVED';
type SeverityFilter = 'ALL' | SeverityLevel;

const STATUS_OPTIONS: { value: StatusFilter; label: string }[] = [
  { value: 'ALL', label: 'All' },
  { value: 'OPEN', label: 'Open' },
  { value: 'ACKNOWLEDGED', label: 'Acknowledged' },
  { value: 'RESOLVED', label: 'Resolved' },
];

/** Medium is left out: the backend never emits it, so the filter would always be empty. */
const SEVERITY_OPTIONS: { value: SeverityFilter; label: string }[] = [
  { value: 'ALL', label: 'All' },
  { value: 'critical', label: SEVERITY_LABEL.critical },
  { value: 'high', label: SEVERITY_LABEL.high },
  { value: 'low', label: SEVERITY_LABEL.low },
];

const STATUS_LABEL: Record<string, string> = {
  OPEN: 'Open',
  ACKNOWLEDGED: 'Acknowledged',
  RESOLVED: 'Resolved',
};

const StatusBadge: React.FC<{ status: string }> = ({ status }) => {
  const key = status.toUpperCase();
  const cls = key === 'OPEN' ? 'noc-badge-open' : key === 'ACKNOWLEDGED' ? 'noc-badge-ack' : 'noc-badge-resolved';
  return <span className={`noc-badge ${cls}`}>{STATUS_LABEL[key] ?? status}</span>;
};

const time = (epochSeconds: number) =>
  new Date(epochSeconds * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });

const fmtValue = (v: number | null, digits = 1) => (v === null ? '—' : v.toFixed(digits));

export const AlertsPage: React.FC<AlertsPageProps> = ({ alertsSummary, onOpenAuth }) => {
  const [alerts, setAlerts] = useState<AlertItemData[]>([]);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [hasLoaded, setHasLoaded] = useState(false);
  const [loadError, setLoadError] = useState<LoadError | null>(null);
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('ALL');
  const [severityFilter, setSeverityFilter] = useState<SeverityFilter>('ALL');
  const [selectedAlert, setSelectedAlert] = useState<AlertItemData | null>(null);
  const [acknowledgingId, setAcknowledgingId] = useState<number | null>(null);
  const [ackError, setAckError] = useState<string | null>(null);

  const fetchAlerts = useCallback(async () => {
    setIsLoading(true);
    try {
      let url = apiUrl('/api/alerts?limit=150');
      if (statusFilter !== 'ALL') url += `&status=${statusFilter}`;
      const backendSeverity = severityFilter === 'ALL' ? null : SEVERITY_BACKEND[severityFilter];
      if (backendSeverity) url += `&severity=${backendSeverity}`;

      const res = await fetch(url, { headers: getAuthHeaders(), credentials: 'include' });
      const data = await readJsonOrThrow<{ items?: AlertItemData[] }>(res);
      setAlerts(data.items || []);
      setLoadError(null);
    } catch (e) {
      setLoadError(describeLoadError(e, 'alerts'));
    } finally {
      setIsLoading(false);
      setHasLoaded(true);
    }
  }, [statusFilter, severityFilter]);

  useEffect(() => {
    // Fetching on mount and on a 5 s timer synchronises with the backend.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    fetchAlerts();
    const interval = setInterval(fetchAlerts, 5000);
    return () => clearInterval(interval);
  }, [fetchAlerts]);

  const handleAcknowledge = async (alert: AlertItemData) => {
    setAcknowledgingId(alert.id);
    setAckError(null);
    try {
      const res = await fetch(apiUrl(`/api/alerts/${alert.id}/acknowledge`), {
        method: 'POST',
        headers: getAuthHeaders(),
        credentials: 'include',
      });
      const data = await readJsonOrThrow<{ alert: AlertItemData }>(res);
      setAlerts(prev => prev.map(a => (a.id === alert.id ? data.alert : a)));
      setSelectedAlert(prev => (prev && prev.id === alert.id ? data.alert : prev));
    } catch (e) {
      const err = describeLoadError(e, 'alerts');
      setAckError(
        err.needsSignIn
          ? `"${alert.type}" wasn't acknowledged because your session has ended. Sign in, then acknowledge it again.`
          : `"${alert.type}" wasn't acknowledged. ${err.body}`
      );
    } finally {
      setAcknowledgingId(null);
    }
  };

  const filtersActive = statusFilter !== 'ALL' || severityFilter !== 'ALL';
  const clearFilters = () => {
    setStatusFilter('ALL');
    setSeverityFilter('ALL');
  };

  const signInButton = (
    <button type="button" className="noc-btn-primary" onClick={onOpenAuth}>
      <KeyRound size={14} aria-hidden="true" /> Sign in
    </button>
  );

  const renderBody = () => {
    if (!hasLoaded) {
      return (
        <div className="noc-state" aria-busy="true">
          <span className="noc-skeleton" style={{ width: '60%' }} />
          <span className="noc-skeleton" style={{ width: '80%' }} />
          <span className="noc-skeleton" style={{ width: '70%' }} />
          <span className="sr-only">Loading alerts…</span>
        </div>
      );
    }
    if (loadError) {
      return (
        <StateMessage
          icon={loadError.needsSignIn ? KeyRound : AlertCircle}
          tone={loadError.needsSignIn ? 'info' : 'critical'}
          title={loadError.title}
          body={loadError.body}
          details={loadError.needsSignIn ? undefined : loadError.details}
          actions={
            loadError.needsSignIn ? signInButton : (
              <button type="button" className="noc-btn-secondary" onClick={fetchAlerts}>
                <RefreshCw size={14} aria-hidden="true" /> Try again
              </button>
            )
          }
        />
      );
    }
    if (alerts.length === 0 && filtersActive) {
      return (
        <StateMessage
          icon={SearchX}
          title="No alerts match these filters"
          body="Other alerts may exist under a different status or severity."
          actions={
            <button type="button" className="noc-btn-secondary" onClick={clearFilters}>
              Clear all filters
            </button>
          }
        />
      );
    }
    if (alerts.length === 0) {
      return (
        <StateMessage
          icon={CheckCircle2}
          tone="ok"
          title="No alerts"
          body="Every monitored condition is within its threshold. Alerts appear here as soon as a rule fires."
        />
      );
    }
    return (
      <div className="noc-table-scroll">
        <table className="noc-data-table">
          <thead>
            <tr>
              <th style={{ width: '112px' }}>Severity</th>
              <th>Alert</th>
              <th style={{ width: '112px' }}>Source</th>
              <th style={{ width: '136px' }}>Observed / limit</th>
              <th style={{ width: '112px' }}>Opened</th>
              <th style={{ width: '128px' }}>Last seen</th>
              <th style={{ width: '120px' }}>Status</th>
              <th style={{ width: '176px', textAlign: 'right' }}>
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {alerts.map(a => {
              const level = toSeverity(a.severity);
              return (
                <tr key={a.id} className={`noc-alert-row ${a.status.toLowerCase()} sev-${level} sev-rail`}>
                  <td><SeverityBadge severity={level} /></td>
                  <td>
                    <div className="noc-alert-title mono">{a.type}</div>
                    <div className="noc-alert-msg">{a.message}</div>
                  </td>
                  <td><span className="mono">{a.source}</span></td>
                  <td>
                    <div className="noc-metric-val mono">
                      {fmtValue(a.observed_value)}
                      {a.threshold_value !== null && <span className="noc-thresh-val"> / {fmtValue(a.threshold_value)}</span>}
                    </div>
                    <div className="noc-metric-name mono">{a.metric_name}</div>
                  </td>
                  <td><span className="mono text-secondary">{time(a.opened_at)}</span></td>
                  <td>
                    <span className="mono text-secondary">{time(a.last_seen_at)}</span>
                    {a.occurrence_count > 1 && (
                      <span className="noc-count-badge mono" aria-label={`seen ${a.occurrence_count} times`}>
                        ×{a.occurrence_count}
                      </span>
                    )}
                  </td>
                  <td><StatusBadge status={a.status} /></td>
                  <td style={{ textAlign: 'right' }}>
                    <div className="noc-actions-cell">
                      {a.status === 'OPEN' && (
                        <button
                          type="button"
                          onClick={() => handleAcknowledge(a)}
                          disabled={acknowledgingId === a.id}
                          className="noc-btn-ack"
                        >
                          <Check size={14} aria-hidden="true" />
                          <span>{acknowledgingId === a.id ? 'Acknowledging…' : 'Acknowledge'}</span>
                        </button>
                      )}
                      <Tooltip label="Inspect alert" alignEnd>
                        <button
                          type="button"
                          onClick={() => setSelectedAlert(a)}
                          className="noc-btn-icon"
                          aria-label={`Inspect alert ${a.type}`}
                        >
                          <Eye size={14} aria-hidden="true" />
                        </button>
                      </Tooltip>
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    );
  };

  const summary = alertsSummary;

  return (
    <div className="noc-page-container">
      <PageHeader
        icon={Bell}
        title="Alerts"
        subtitle="Threshold rules on live telemetry. Most need several bad samples in a row; an unreachable target or stale probe data raises an alert at once."
        actions={
          <button type="button" onClick={fetchAlerts} className="noc-btn-secondary" disabled={isLoading && !hasLoaded}>
            <RefreshCw size={14} className={isLoading ? 'noc-spin' : ''} aria-hidden="true" />
            <span>{isLoading && hasLoaded ? 'Refreshing…' : 'Refresh alerts'}</span>
          </button>
        }
      />

      <section className="noc-summary-grid" aria-label="Active alerts by severity">
        <div className="noc-card noc-summary-card">
          <span className="noc-summary-label">Active</span>
          <span className="noc-summary-value mono">{summary ? summary.total_active : '—'}</span>
          <span className="noc-summary-sub">
            {summary ? `${summary.open_count} open, ${summary.acknowledged_count} acknowledged` : 'Waiting for live data'}
          </span>
        </div>
        {(
          [
            ['critical', summary?.critical_count, 'Act now'],
            ['high', summary?.warning_count, 'Threshold breached'],
            ['low', summary?.info_count, 'For awareness'],
          ] as const
        ).map(([level, count, hint]) => (
          <div key={level} className={`noc-card noc-summary-card sev-${level}${count ? ' sev-rail' : ''}`}>
            <span className="noc-summary-label">{SEVERITY_LABEL[level]}</span>
            <span className="noc-summary-value mono" style={count ? { color: 'var(--sev)' } : undefined}>
              {count ?? '—'}
            </span>
            <span className="noc-summary-sub">{hint}</span>
          </div>
        ))}
      </section>

      <div className="noc-card noc-filter-bar" role="group" aria-label="Filter alerts">
        <div className="noc-filter-bar__group">
          <span className="noc-filter-bar__label" id="alerts-status-label">Status</span>
          <div className="seg" role="group" aria-labelledby="alerts-status-label">
            {STATUS_OPTIONS.map(o => (
              <button
                key={o.value}
                type="button"
                className="seg__btn"
                aria-pressed={statusFilter === o.value}
                onClick={() => setStatusFilter(o.value)}
              >
                {o.label}
              </button>
            ))}
          </div>
        </div>
        <div className="noc-filter-bar__group">
          <span className="noc-filter-bar__label" id="alerts-sev-label">Severity</span>
          <div className="seg" role="group" aria-labelledby="alerts-sev-label">
            {SEVERITY_OPTIONS.map(o => (
              <button
                key={o.value}
                type="button"
                className="seg__btn"
                aria-pressed={severityFilter === o.value}
                onClick={() => setSeverityFilter(o.value)}
              >
                {o.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      <div aria-live="polite">
        {ackError && (
          <div className="noc-notice tone-critical">
            <AlertCircle size={14} aria-hidden="true" />
            <span>{ackError}</span>
          </div>
        )}
      </div>

      <div className="noc-card noc-table-card">{renderBody()}</div>

      <SlideOver
        open={selectedAlert !== null}
        onClose={() => setSelectedAlert(null)}
        badge={selectedAlert && <SeverityBadge severity={selectedAlert.severity} />}
        title={selectedAlert?.type ?? ''}
        footer={
          selectedAlert && (
            <>
              <button type="button" className="noc-btn-secondary" onClick={() => setSelectedAlert(null)}>
                Close
              </button>
              {selectedAlert.status === 'OPEN' && (
                <button
                  type="button"
                  onClick={() => handleAcknowledge(selectedAlert)}
                  className="noc-btn-primary"
                  disabled={acknowledgingId === selectedAlert.id}
                >
                  <Check size={14} aria-hidden="true" />
                  {acknowledgingId === selectedAlert.id ? 'Acknowledging…' : 'Acknowledge alert'}
                </button>
              )}
            </>
          )
        }
      >
        {selectedAlert && (
          <>
            <p className="noc-modal-message">{selectedAlert.message}</p>
            <dl className="detail-list">
              <dt>Status</dt>
              <dd><StatusBadge status={selectedAlert.status} /></dd>
              <dt>Source</dt>
              <dd className="mono">{selectedAlert.source}</dd>
              <dt>Metric</dt>
              <dd className="mono">{selectedAlert.metric_name}</dd>
              <dt>Observed</dt>
              <dd className="mono">{selectedAlert.observed_value === null ? 'Not recorded' : selectedAlert.observed_value.toFixed(2)}</dd>
              <dt>Limit</dt>
              <dd className="mono">{selectedAlert.threshold_value === null ? 'No fixed limit' : selectedAlert.threshold_value.toFixed(2)}</dd>
              <dt>Times seen</dt>
              <dd className="mono">{selectedAlert.occurrence_count}</dd>
              <dt>Opened (UTC)</dt>
              <dd className="mono">{selectedAlert.opened_at_utc}</dd>
              <dt>Last seen (UTC)</dt>
              <dd className="mono">{selectedAlert.last_seen_at_utc}</dd>
              <dt>Acknowledged</dt>
              <dd className="mono">{selectedAlert.acknowledged_at_utc || 'Not yet'}</dd>
              <dt>Resolved</dt>
              <dd className="mono">{selectedAlert.resolved_at_utc || 'Condition still active'}</dd>
              <dt>Alert ID</dt>
              <dd className="mono">{selectedAlert.alert_id}</dd>
            </dl>
          </>
        )}
      </SlideOver>
    </div>
  );
};
