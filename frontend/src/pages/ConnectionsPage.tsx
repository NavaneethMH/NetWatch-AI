import React, { useState, useMemo } from 'react';
import { SortableTh } from '../components/tables/SortableTh';
import { useApiData } from '../hooks/useApiData';
import { AlertCircle, GitCommit, Network, RefreshCw, Search, SearchX, ShieldCheck } from 'lucide-react';
import { PageHeader } from '../components/ui/PageHeader';
import { SlideOver } from '../components/ui/SlideOver';
import { LoadFailure } from '../components/ui/LoadFailure';
import { StateMessage } from '../components/ui/StateMessage';
import type { ConnectionItem, ConnectionListResponse, ConnectionSummary } from '../types/telemetry';

interface ConnectionsPageProps {
  connectionSummary?: ConnectionSummary | null;
  onOpenAuth: () => void;
}

type SortField = 'process_name' | 'pid' | 'protocol' | 'local_port' | 'remote_port' | 'state' | 'last_observed';
type SortOrder = 'asc' | 'desc';

export const ConnectionsPage: React.FC<ConnectionsPageProps> = ({ connectionSummary, onOpenAuth }) => {
  const [selectedConn, setSelectedConn] = useState<ConnectionItem | null>(null);

  // Filters
  const [search, setSearch] = useState<string>('');
  const [protoFilter, setProtoFilter] = useState<'ALL' | 'TCP' | 'UDP'>('ALL');
  const [stateFilter, setStateFilter] = useState<string>('ALL');
  const [procFilter, setProcFilter] = useState<string>('');

  // Sorting
  const [sortField, setSortField] = useState<SortField>('state');
  const [sortOrder, setSortOrder] = useState<SortOrder>('asc');

  const params = new URLSearchParams({ limit: '500' });
  if (protoFilter !== 'ALL') params.append('protocol', protoFilter);
  if (stateFilter !== 'ALL') params.append('state', stateFilter);
  if (procFilter.trim()) params.append('process', procFilter.trim());
  if (search.trim()) params.append('search', search.trim());

  // Reads the collector's last scan, and follows it every 5 seconds.
  const { data, error, isLoading: loading, isOutdated, refresh: fetchConnections } =
    useApiData<ConnectionListResponse>(`/api/connections?${params}`, 'connections', 5000);
  const connections = useMemo(() => data?.items ?? [], [data]);
  const hasLoaded = data !== null || error !== null;

  const handleSort = (field: SortField) => {
    if (sortField === field) {
      setSortOrder(prev => (prev === 'asc' ? 'desc' : 'asc'));
    } else {
      setSortField(field);
      setSortOrder('asc');
    }
  };

  const sortedConnections = useMemo(() => {
    const items = [...connections];
    items.sort((a, b) => {
      let vA: any = a[sortField];
      let vB: any = b[sortField];

      if (sortField === 'local_port') {
        vA = a.local_port ?? -1;
        vB = b.local_port ?? -1;
      } else if (sortField === 'remote_port') {
        vA = a.remote_port ?? -1;
        vB = b.remote_port ?? -1;
      } else if (sortField === 'pid') {
        vA = a.pid ?? -1;
        vB = b.pid ?? -1;
      } else if (sortField === 'process_name') {
        vA = (a.process_name || 'zzz').toLowerCase();
        vB = (b.process_name || 'zzz').toLowerCase();
      } else if (typeof vA === 'string') {
        vA = vA.toLowerCase();
        vB = (vB || '').toLowerCase();
      }

      if (vA < vB) return sortOrder === 'asc' ? -1 : 1;
      if (vA > vB) return sortOrder === 'asc' ? 1 : -1;
      return 0;
    });
    return items;
  }, [connections, sortField, sortOrder]);

  // Unique states present in connections for state filter dropdown
  const availableStates = useMemo(() => {
    const s = new Set<string>();
    connections.forEach(c => {
      if (c.state) s.add(c.state.toUpperCase());
    });
    return Array.from(s).sort();
  }, [connections]);

  const getStateBadgeClass = (st: string) => {
    const u = (st || '').toUpperCase();
    if (u === 'ESTABLISHED') return 'state-badge--established';
    if (u === 'LISTEN') return 'state-badge--listen';
    if (u === 'TIME_WAIT') return 'state-badge--timewait';
    if (u === 'CLOSE_WAIT') return 'state-badge--closewait';
    return 'state-badge--other';
  };

  const filtersActive = search.trim() !== '' || procFilter.trim() !== '' || protoFilter !== 'ALL' || stateFilter !== 'ALL';
  const clearFilters = () => {
    setSearch('');
    setProcFilter('');
    setProtoFilter('ALL');
    setStateFilter('ALL');
  };

  const renderBody = () => {
    if (!hasLoaded || (isOutdated && connections.length === 0)) {
      return (
        <div className="noc-state" aria-busy="true">
          <span className="noc-skeleton" style={{ width: '60%' }} />
          <span className="noc-skeleton" style={{ width: '80%' }} />
          <span className="noc-skeleton" style={{ width: '70%' }} />
          <span className="sr-only">Loading connections…</span>
        </div>
      );
    }
    if (error && !data) {
      return <LoadFailure error={error} onRetry={fetchConnections} onSignIn={onOpenAuth} />;
    }
    if (connections.length === 0 && filtersActive) {
      return (
        <StateMessage
          icon={SearchX}
          title="No connections match these filters"
          body="Other sockets may be open under a different protocol, state or process."
          actions={
            <button type="button" className="noc-btn-secondary" onClick={clearFilters}>
              Clear all filters
            </button>
          }
        />
      );
    }
    if (connections.length === 0) {
      return (
        <StateMessage
          icon={Network}
          title="No open sockets observed"
          body="The collector hasn't reported any sockets on this host yet. It scans every few seconds."
          actions={
            <button type="button" className="noc-btn-secondary" onClick={() => fetchConnections()}>
              <RefreshCw size={14} aria-hidden="true" /> Refresh connections
            </button>
          }
        />
      );
    }
    return (
      <div className="noc-table-scroll">
        <table className="connections-table" id="connections-data-table">
          <thead>
            <tr>
              <SortableTh label="Process" active={sortField === 'process_name'} dir={sortOrder} onSort={() => handleSort('process_name')} />
              <SortableTh label="PID" active={sortField === 'pid'} dir={sortOrder} onSort={() => handleSort('pid')} style={{ width: '80px' }} />
              <SortableTh label="Protocol" active={sortField === 'protocol'} dir={sortOrder} onSort={() => handleSort('protocol')} style={{ width: '96px' }} />
              <SortableTh label="Local endpoint" active={sortField === 'local_port'} dir={sortOrder} onSort={() => handleSort('local_port')} />
              <SortableTh label="Remote endpoint" active={sortField === 'remote_port'} dir={sortOrder} onSort={() => handleSort('remote_port')} />
              <SortableTh label="State" active={sortField === 'state'} dir={sortOrder} onSort={() => handleSort('state')} style={{ width: '136px' }} />
            </tr>
          </thead>
          <tbody>
            {sortedConnections.map((c) => {
              const isSelected = selectedConn?.id === c.id;
              const open = () => setSelectedConn(c);
              return (
                <tr
                  key={c.id}
                  className="noc-row-clickable"
                  tabIndex={0}
                  aria-label={`Inspect ${c.protocol} socket ${c.local_ip || '*'}:${c.local_port ?? '*'}${c.process_name ? ` (${c.process_name})` : ''}`}
                  onClick={open}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      open();
                    }
                  }}
                  style={{ background: isSelected ? 'var(--bg-card-hover)' : undefined }}
                >
                  <td>
                    {c.process_name ? (
                      <span className="proc-name">{c.process_name}</span>
                    ) : (
                      <span className="proc-unknown">
                        {c.pid !== null ? 'Unavailable' : 'System / kernel'}
                      </span>
                    )}
                  </td>
                  <td>
                    <span className="mono" style={{ color: c.pid !== null ? 'var(--text-main)' : 'var(--text-muted)' }}>
                      {c.pid ?? '—'}
                    </span>
                  </td>
                  <td>
                    <span className={`proto-badge proto-badge--${c.protocol.toLowerCase()}`}>
                      {c.protocol}
                    </span>
                  </td>
                  <td>
                    <span className="endpoint-mono">
                      {c.local_ip || '*'}:
                      <span className="endpoint-port">{c.local_port ?? '*'}</span>
                    </span>
                  </td>
                  <td>
                    <span className="endpoint-mono">
                      {c.remote_ip ? (
                        <>
                          {c.remote_ip}:
                          <span className="endpoint-port">{c.remote_port ?? '*'}</span>
                        </>
                      ) : (
                        <span style={{ color: 'var(--text-muted)' }}>* : *</span>
                      )}
                    </span>
                  </td>
                  <td>
                    <span className={`state-badge ${getStateBadgeClass(c.state)}`}>
                      {c.state}
                    </span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    );
  };

  return (
    <div className="page-container">
      <PageHeader
        icon={GitCommit}
        title="Connections"
        subtitle="Sockets open on this host, mapped to the process that owns them. Refreshes every 5 seconds."
        actions={
          <button
            type="button"
            onClick={() => fetchConnections()}
            className="noc-btn-secondary"
            disabled={loading}
          >
            <RefreshCw size={14} className={loading ? 'spin' : ''} aria-hidden="true" />
            Refresh connections
          </button>
        }
      />

      {/* Summary from the live stream */}
      <div className="conn-kpi-bar">
        <div className="conn-kpi-card">
          <span className="conn-kpi-label">Total sockets</span>
          <span className="conn-kpi-val mono">{connectionSummary?.total ?? (hasLoaded && !error ? connections.length : '—')}</span>
        </div>
        <div className="conn-kpi-card">
          <span className="conn-kpi-label">Established</span>
          <span className="conn-kpi-val mono">{connectionSummary?.established ?? '—'}</span>
        </div>
        <div className="conn-kpi-card">
          <span className="conn-kpi-label">Listening</span>
          <span className="conn-kpi-val mono">{connectionSummary?.listening ?? '—'}</span>
        </div>
        <div className="conn-kpi-card">
          <span className="conn-kpi-label">TCP / UDP</span>
          <span className="conn-kpi-val mono">
            {connectionSummary ? `${connectionSummary.tcp} / ${connectionSummary.udp}` : '—'}
          </span>
        </div>
        <div className="conn-kpi-card">
          <span className="conn-kpi-label">Scan time</span>
          <span className="conn-kpi-val mono">
            {connectionSummary?.scan_duration_ms != null ? `${connectionSummary.scan_duration_ms} ms` : '—'}
          </span>
        </div>
      </div>

      {/* Filters */}
      <div className="noc-card noc-filter-bar" role="search" aria-label="Filter connections">
        <div className="noc-filter-bar__group" style={{ flex: '1 1 240px' }}>
          <label className="noc-filter-bar__label" htmlFor="conn-search">Search</label>
          <div className="noc-input-icon">
            <Search size={14} aria-hidden="true" />
            <input
              id="conn-search"
              type="search"
              placeholder="IP, port, process or PID"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="devices-search-input"
            />
          </div>
        </div>
        <div className="noc-filter-bar__group">
          <span className="noc-filter-bar__label" id="conn-proto-label">Protocol</span>
          <div className="seg" role="group" aria-labelledby="conn-proto-label">
            {(['ALL', 'TCP', 'UDP'] as const).map(p => (
              <button
                key={p}
                type="button"
                className="seg__btn"
                aria-pressed={protoFilter === p}
                onClick={() => setProtoFilter(p)}
              >
                {p === 'ALL' ? 'All' : p}
              </button>
            ))}
          </div>
        </div>
        <div className="noc-filter-bar__group">
          <label className="noc-filter-bar__label" htmlFor="conn-state">State</label>
          <select
            id="conn-state"
            value={stateFilter}
            onChange={(e) => setStateFilter(e.target.value)}
            className="devices-select"
          >
            <option value="ALL">All states</option>
            {availableStates.map(st => (
              <option key={st} value={st}>{st}</option>
            ))}
          </select>
        </div>
        <div className="noc-filter-bar__group">
          <label className="noc-filter-bar__label" htmlFor="conn-proc">Process</label>
          <input
            id="conn-proc"
            type="text"
            placeholder="e.g. chrome.exe"
            value={procFilter}
            onChange={(e) => setProcFilter(e.target.value)}
            className="devices-search-input"
            style={{ width: '176px' }}
          />
        </div>
      </div>

      {error && data && (
        <div className="noc-notice tone-critical" role="alert">
          <AlertCircle size={14} aria-hidden="true" />
          <span>{error.title}. Showing the last successful scan.</span>
        </div>
      )}

      {connectionSummary?.status === 'STALE' && (
        <div className="noc-notice tone-warning" role="alert">
          <AlertCircle size={14} aria-hidden="true" />
          <span>
            Connection scans are failing, so this list is out of date. {connectionSummary.error ?? ''}
          </span>
        </div>
      )}

      <div className="connections-table-container" aria-busy={isOutdated}>{renderBody()}</div>

      <div className="conn-footer">
        <span className="conn-footer__note">
          <ShieldCheck size={14} aria-hidden="true" />
          Local socket metadata only. No payload inspection or remote probing.
        </span>
        {hasLoaded && connections.length > 0 && (
          <span aria-live="polite">
            Showing {sortedConnections.length} connection{sortedConnections.length === 1 ? '' : 's'}
          </span>
        )}
      </div>

      <SlideOver
        open={selectedConn !== null}
        onClose={() => setSelectedConn(null)}
        title={selectedConn?.process_name || 'Unattributed socket'}
        badge={<GitCommit size={16} aria-hidden="true" style={{ color: 'var(--accent-cyan)', flexShrink: 0 }} />}
        footer={
          <button type="button" className="noc-btn-secondary" onClick={() => setSelectedConn(null)}>
            Close
          </button>
        }
      >
        {selectedConn && (
          <dl className="detail-list" style={{ marginTop: 0 }}>
            <dt>Process</dt>
            <dd className="mono">{selectedConn.process_name || 'Unavailable (elevated or system)'}</dd>
            <dt>PID</dt>
            <dd className="mono">{selectedConn.pid ?? '—'}</dd>
            <dt>Protocol</dt>
            <dd className="mono">{selectedConn.protocol} ({selectedConn.family || 'IPv4'})</dd>
            <dt>State</dt>
            <dd>
              <span className={`state-badge ${getStateBadgeClass(selectedConn.state)}`}>{selectedConn.state}</span>
            </dd>
            <dt>Local endpoint</dt>
            <dd className="mono">{selectedConn.local_ip || '*'}:{selectedConn.local_port ?? '*'}</dd>
            <dt>Remote endpoint</dt>
            <dd className="mono">
              {selectedConn.remote_ip ? `${selectedConn.remote_ip}:${selectedConn.remote_port ?? '*'}` : 'None (listening or unbound)'}
            </dd>
            <dt>First observed</dt>
            <dd className="mono">{selectedConn.first_observed_utc || '—'}</dd>
            <dt>Last observed</dt>
            <dd className="mono">{selectedConn.last_observed_utc || '—'}</dd>
            <dt>Socket key</dt>
            <dd className="mono">{selectedConn.id}</dd>
          </dl>
        )}
      </SlideOver>
    </div>
  );
};
