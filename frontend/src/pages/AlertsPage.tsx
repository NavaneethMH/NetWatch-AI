import React, { useMemo, useState } from 'react';
import { Bell, CheckCircle2, Eye, Check, RefreshCw, Search, SearchX, AlertCircle, Info } from 'lucide-react';
import type { AlertItemData, AlertSummaryData } from '../types/telemetry';
import { useApiData } from '../hooks/useApiData';
import { apiFetch } from '../utils/api';
import { describeLoadError, isTimeout, readJsonOrThrow } from '../utils/loadError';
import { bySeverity, SEVERITY_BACKEND, SEVERITY_LABEL, toSeverity } from '../utils/severity';
import type { SeverityLevel } from '../utils/severity';
import { AlertTrend } from '../components/charts/AlertTrend';
import { LoadFailure } from '../components/ui/LoadFailure';
import { PageHeader } from '../components/ui/PageHeader';
import { SeverityBadge } from '../components/ui/SeverityBadge';
import { SlideOver } from '../components/ui/SlideOver';
import { StateMessage } from '../components/ui/StateMessage';
import { Tooltip } from '../components/ui/Tooltip';

interface AlertsPageProps {
  alertsSummary: AlertSummaryData | null;
  onOpenAuth: () => void;
}

type StatusFilter = 'ACTIVE' | 'OPEN' | 'ACKNOWLEDGED' | 'RESOLVED' | 'ALL';
type SeverityFilter = 'ALL' | SeverityLevel;
type CategoryFilter = 'ALL' | 'threat' | 'connectivity' | 'host' | 'monitoring';

const STATUS_OPTIONS: { value: StatusFilter; label: string }[] = [
  { value: 'ACTIVE', label: 'Active' },
  { value: 'OPEN', label: 'New' },
  { value: 'ACKNOWLEDGED', label: 'Acknowledged' },
  { value: 'RESOLVED', label: 'Resolved' },
  { value: 'ALL', label: 'All' },
];

/** Each list asks for at most this many alerts, newest first. */
const ALERT_LIMIT = 150;

type AlertList = { items: AlertItemData[] };

const SEVERITY_OPTIONS: { value: SeverityFilter; label: string }[] = [
  { value: 'ALL', label: 'All' },
  { value: 'critical', label: SEVERITY_LABEL.critical },
  { value: 'high', label: SEVERITY_LABEL.high },
  { value: 'medium', label: SEVERITY_LABEL.medium },
  { value: 'low', label: SEVERITY_LABEL.low },
];

const CATEGORY_OPTIONS: { value: CategoryFilter; label: string }[] = [
  { value: 'ALL', label: 'All' },
  { value: 'threat', label: 'Possible threats' },
  { value: 'connectivity', label: 'Connectivity' },
  { value: 'host', label: 'This host' },
  { value: 'monitoring', label: 'Monitoring' },
];

const STATUS_LABEL: Record<string, string> = {
  OPEN: 'New',
  ACKNOWLEDGED: 'Acknowledged',
  RESOLVED: 'Resolved',
};

const StatusBadge: React.FC<{ status: string }> = ({ status }) => {
  const key = status.toUpperCase();
  const cls = key === 'OPEN' ? 'noc-badge-open' : key === 'ACKNOWLEDGED' ? 'noc-badge-ack' : 'noc-badge-resolved';
  return <span className={`noc-badge ${cls}`}>{STATUS_LABEL[key] ?? status}</span>;
};

/** Time alone for today; older alerts also need their date. */
const describeTime = (epochSeconds: number) => {
  const d = new Date(epochSeconds * 1000);
  return {
    iso: d.toISOString(),
    date: d.toDateString() === new Date().toDateString()
      ? null
      : d.toLocaleDateString([], { day: 'numeric', month: 'short' }),
    clock: d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }),
  };
};

const AlertTime: React.FC<{ at: number }> = ({ at }) => {
  const { iso, date, clock } = describeTime(at);
  return (
    <time className="noc-alert-time mono" dateTime={iso}>
      {date && <span>{date}</span>}
      <span>{clock}</span>
    </time>
  );
};

const fmtValue = (v: number | null, digits = 1) => (v === null ? '—' : v.toFixed(digits));

export const AlertsPage: React.FC<AlertsPageProps> = ({ alertsSummary, onOpenAuth }) => {
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('ACTIVE');
  const [search, setSearch] = useState('');
  const [severityFilter, setSeverityFilter] = useState<SeverityFilter>('ALL');
  const [categoryFilter, setCategoryFilter] = useState<CategoryFilter>('ALL');
  const [selectedAlert, setSelectedAlert] = useState<AlertItemData | null>(null);
  const [acknowledgingId, setAcknowledgingId] = useState<number | null>(null);
  const [ackError, setAckError] = useState<string | null>(null);

  const pathFor = (status: string | null) => {
    const params = new URLSearchParams({ limit: String(ALERT_LIMIT) });
    if (status) params.append('status', status);
    if (severityFilter !== 'ALL') params.append('severity', SEVERITY_BACKEND[severityFilter]);
    if (categoryFilter !== 'ALL') params.append('category', categoryFilter);
    return `/api/alerts?${params}`;
  };
  // "Active" is new plus acknowledged: the API filters one status at a time.
  const isActive = statusFilter === 'ACTIVE';
  const first = useApiData<AlertList>(
    pathFor(isActive ? 'OPEN' : statusFilter === 'ALL' ? null : statusFilter), 'alerts', 5000,
  );
  const second = useApiData<AlertList>(isActive ? pathFor('ACKNOWLEDGED') : null, 'alerts', 5000);

  const loadError = first.error ?? (isActive ? second.error : null);
  const isLoading = first.isLoading || (isActive && second.isLoading);
  const isOutdated = first.isOutdated || (isActive && second.isOutdated);
  const fetchAlerts = () => {
    first.refresh();
    if (isActive) second.refresh();
  };
  const update = (change: (prev: AlertList) => AlertList) => {
    first.update(change);
    if (isActive) second.update(change);
  };

  const listed = useMemo<AlertItemData[] | null>(() => {
    if (!first.data || (isActive && !second.data)) return null;
    if (!isActive) return first.data.items;
    const byId = new Map([...first.data.items, ...second.data!.items].map(a => [a.id, a]));
    return [...byId.values()].sort(bySeverity);
  }, [first.data, second.data, isActive]);
  const data = listed;
  // The API never says how many more there are, so a full list means "maybe more".
  const capped = (first.data?.items.length ?? 0) >= ALERT_LIMIT || (listed?.length ?? 0) > ALERT_LIMIT
    || (isActive && (second.data?.items.length ?? 0) >= ALERT_LIMIT);

  const query = search.trim().toLowerCase();
  const alerts = useMemo(() => {
    const items = (listed ?? []).slice(0, ALERT_LIMIT);
    if (!query) return items;
    return items.filter(a => [a.title, a.message, a.source, a.type].some(v => v.toLowerCase().includes(query)));
  }, [listed, query]);
  const hasLoaded = data !== null || loadError !== null;

  const handleAcknowledge = async (alert: AlertItemData) => {
    setAcknowledgingId(alert.id);
    setAckError(null);
    try {
      const res = await apiFetch(`/api/alerts/${alert.id}/acknowledge`, { method: 'POST' });
      const answer = await readJsonOrThrow<{ alert: AlertItemData }>(res);
      update(prev => ({ ...prev, items: prev.items.map(a => (a.id === alert.id ? answer.alert : a)) }));
      setSelectedAlert(prev => (prev && prev.id === alert.id ? answer.alert : prev));
    } catch (e) {
      const err = describeLoadError(e, 'alerts');
      if (isTimeout(e)) fetchAlerts();
      setAckError(
        isTimeout(e)
          ? `The backend didn't answer in time, so "${alert.title}" may or may not be acknowledged. The list below shows its state once it reloads.`
          : err.needsSignIn
          ? `"${alert.title}" wasn't acknowledged because your session has ended. Sign in, then acknowledge it again.`
          : `"${alert.title}" wasn't acknowledged. ${err.body}`
      );
    } finally {
      setAcknowledgingId(null);
    }
  };

  const filtersActive = statusFilter !== 'ACTIVE' || severityFilter !== 'ALL' || categoryFilter !== 'ALL' || query !== '';
  const clearFilters = () => {
    setCategoryFilter('ALL');
    setStatusFilter('ACTIVE');
    setSeverityFilter('ALL');
    setSearch('');
  };

  const statusCount = (value: StatusFilter): number | null => {
    if (!alertsSummary) return null;
    if (value === 'ACTIVE') return alertsSummary.total_active;
    if (value === 'OPEN') return alertsSummary.open_count;
    if (value === 'ACKNOWLEDGED') return alertsSummary.acknowledged_count;
    return null; // The live summary only counts active alerts.
  };

  const renderBody = () => {
    // Rows or "no alerts" from the previous filter must not answer for this one.
    if (!hasLoaded || isOutdated) {
      return (
        <div className="noc-state" aria-busy="true">
          <span className="noc-skeleton" style={{ width: '60%' }} />
          <span className="noc-skeleton" style={{ width: '80%' }} />
          <span className="noc-skeleton" style={{ width: '70%' }} />
          <span className="sr-only">Loading alerts…</span>
        </div>
      );
    }
    if (loadError && !data) {
      return <LoadFailure error={loadError} onRetry={fetchAlerts} onSignIn={onOpenAuth} />;
    }
    if (alerts.length === 0 && filtersActive) {
      return (
        <StateMessage
          icon={SearchX}
          title="No alerts match these filters"
          body="Other alerts may exist under a different category, status or severity."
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
          title="No active alerts"
          body="Every monitored condition is within its limit. Alerts appear here as soon as a rule fires. Resolved alerts are under Resolved."
        />
      );
    }
    return (
      <div className="noc-table-scroll">
        <table className="noc-data-table alerts-table">
          <thead>
            <tr>
              <th>Severity</th>
              <th style={{ width: '40%' }}>Alert</th>
              <th>Source</th>
              <th>Observed / limit</th>
              <th>Opened</th>
              <th>Last seen</th>
              <th>Status</th>
              <th style={{ textAlign: 'right' }}>
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {alerts.map(a => {
              const level = toSeverity(a.severity);
              return (
                <tr key={a.id} className={`noc-alert-row ${a.status.toLowerCase()} sev-${level} sev-rail`}>
                  <td data-label="Severity"><SeverityBadge severity={level} /></td>
                  <td data-label="Alert" className="alerts-table__alert">
                    <div className="noc-alert-title">{a.title}</div>
                    <div className="noc-alert-msg">{a.message}</div>
                  </td>
                  <td data-label="Source"><span className="mono">{a.source}</span></td>
                  <td data-label="Observed / limit">
                    <div className="noc-metric-val mono">
                      {fmtValue(a.observed_value)}
                      {a.threshold_value !== null && <span className="noc-thresh-val"> / {fmtValue(a.threshold_value)}</span>}
                    </div>
                  </td>
                  <td data-label="Opened"><AlertTime at={a.opened_at} /></td>
                  <td data-label="Last seen">
                    <AlertTime at={a.last_seen_at} />
                    {a.occurrence_count > 1 && (
                      <span className="noc-count-badge mono" aria-label={`seen ${a.occurrence_count} times`}>
                        ×{a.occurrence_count}
                      </span>
                    )}
                  </td>
                  <td data-label="Status"><StatusBadge status={a.status} /></td>
                  <td className="alerts-table__actions">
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
                          aria-label={`Inspect alert: ${a.title}`}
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
        subtitle="Rules on live telemetry. Most wait for a problem to persist before raising an alert. Possible threats are unusual patterns to check, not confirmed attacks."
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
            {summary ? `${summary.open_count} new, ${summary.acknowledged_count} acknowledged` : 'Waiting for live data'}
          </span>
        </div>
        {(
          [
            ['critical', summary?.critical_count, 'Act now'],
            ['high', summary?.warning_count, 'Look soon'],
            ['medium', summary?.medium_count, 'Worth checking'],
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

      <AlertTrend />

      <div className="noc-card noc-filter-bar" role="group" aria-label="Filter alerts">
        <div className="noc-filter-bar__group" style={{ flex: '1 1 220px' }}>
          <label className="noc-filter-bar__label" htmlFor="alerts-search">Search</label>
          <div className="noc-input-icon">
            <Search size={14} aria-hidden="true" />
            <input
              id="alerts-search"
              type="search"
              placeholder="Title, source or rule"
              value={search}
              onChange={e => setSearch(e.target.value)}
              className="devices-search-input"
            />
          </div>
        </div>
        <div className="noc-filter-bar__group">
          <span className="noc-filter-bar__label" id="alerts-category-label">Category</span>
          <div className="seg" role="group" aria-labelledby="alerts-category-label">
            {CATEGORY_OPTIONS.map(o => (
              <button
                key={o.value}
                type="button"
                className="seg__btn"
                aria-pressed={categoryFilter === o.value}
                onClick={() => setCategoryFilter(o.value)}
              >
                {o.label}
              </button>
            ))}
          </div>
        </div>
        <div className="noc-filter-bar__group">
          <span className="noc-filter-bar__label" id="alerts-status-label">Status</span>
          <div className="seg" role="group" aria-labelledby="alerts-status-label">
            {STATUS_OPTIONS.map(o => {
              const n = statusCount(o.value);
              return (
                <button
                  key={o.value}
                  type="button"
                  className="seg__btn"
                  aria-pressed={statusFilter === o.value}
                  onClick={() => setStatusFilter(o.value)}
                >
                  {o.label}
                  {n !== null && <>{' '}<span className="seg__count mono">{n}</span></>}
                </button>
              );
            })}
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

      {loadError && data && (
        <div className="noc-notice tone-critical" role="alert">
          <AlertCircle size={14} aria-hidden="true" />
          <span>{loadError.title}. Showing the last alerts that loaded.</span>
        </div>
      )}

      {hasLoaded && data && (
        <p className="alerts-count" aria-live="polite">
          {query ? `${alerts.length} of ${data.length} loaded alerts match "${search.trim()}". ` : `Showing ${alerts.length} ${alerts.length === 1 ? 'alert' : 'alerts'}. `}
          {capped && (
            <span className="alerts-count__cap">
              <Info size={12} aria-hidden="true" /> Only the {ALERT_LIMIT} most recent alerts are shown. Narrow the filters to see older ones.
            </span>
          )}
        </p>
      )}

      <div className="noc-card noc-table-card">{renderBody()}</div>

      <SlideOver
        open={selectedAlert !== null}
        onClose={() => setSelectedAlert(null)}
        badge={selectedAlert && <SeverityBadge severity={selectedAlert.severity} />}
        title={selectedAlert?.title ?? ''}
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

            {selectedAlert.evidence.length > 0 && (
              <section className="alert-detail" aria-labelledby="alert-evidence-title">
                <h3 className="alert-detail__title" id="alert-evidence-title">Evidence</h3>
                <dl className="detail-list">
                  {selectedAlert.evidence.map(e => (
                    <React.Fragment key={e.label}>
                      <dt>{e.label}</dt>
                      <dd className="mono">{e.value}</dd>
                    </React.Fragment>
                  ))}
                </dl>
              </section>
            )}

            {selectedAlert.explanation && (
              <section className="alert-detail" aria-labelledby="alert-meaning-title">
                <h3 className="alert-detail__title" id="alert-meaning-title">What it means</h3>
                <p>{selectedAlert.explanation}</p>
                {selectedAlert.common_causes.length > 0 && (
                  <>
                    <p>Usual causes to rule out first:</p>
                    <ul>
                      {selectedAlert.common_causes.map(c => <li key={c}>{c}</li>)}
                    </ul>
                  </>
                )}
              </section>
            )}

            <section className="alert-detail" aria-labelledby="alert-details-title">
              <h3 className="alert-detail__title" id="alert-details-title">Details</h3>
              <dl className="detail-list">
                <dt>Status</dt>
                <dd><StatusBadge status={selectedAlert.status} /></dd>
                <dt>Rule</dt>
                <dd className="mono">{selectedAlert.type}</dd>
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
            </section>
          </>
        )}
      </SlideOver>
    </div>
  );
};
