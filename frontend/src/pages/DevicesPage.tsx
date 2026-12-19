import React, { useState } from 'react';
import { SortableTh } from '../components/tables/SortableTh';

import {
  Monitor,
  Wifi,
  RefreshCw,
  Search,
  AlertCircle,
  CheckCircle2,
  Clock,
  X,
  Info,
  Loader2,
  SearchX,
} from 'lucide-react';
import type { DeviceItem, DeviceListResponse, DiscoveryStatus, DeviceSummary } from '../types/telemetry';
import { useApiData } from '../hooks/useApiData';
import { apiFetch } from '../utils/api';
import { isTimeout } from '../utils/loadError';
import { LoadFailure } from '../components/ui/LoadFailure';
import { PageHeader } from '../components/ui/PageHeader';
import { SlideOver } from '../components/ui/SlideOver';
import { StateMessage } from '../components/ui/StateMessage';
import { Tooltip } from '../components/ui/Tooltip';

interface DevicesPageProps {
  deviceSummary?: DeviceSummary | null;
  onOpenAuth: () => void;
}

// ─── Helpers ────────────────────────────────────────────────────────────────

function formatRelativeTime(unixTs: number): string {
  const diffSec = Math.floor(Date.now() / 1000 - unixTs);
  if (diffSec < 60) return `${diffSec}s ago`;
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`;
  return `${Math.floor(diffSec / 86400)}d ago`;
}

function formatMac(mac: string | null): string {
  return mac ?? '—';
}

function formatHostname(hostname: string | null): string {
  return hostname ?? 'Unknown device';
}

// ─── Status Badge ────────────────────────────────────────────────────────────

const StatusBadge: React.FC<{ status: string }> = ({ status }) => {
  const cfg: Record<string, { color: string; icon: React.ReactNode; label: string }> = {
    ONLINE: {
      color: 'status-badge--online',
      icon: <CheckCircle2 size={12} aria-hidden="true" />,
      label: 'Online',
    },
    OFFLINE: {
      color: 'status-badge--offline',
      icon: <X size={12} aria-hidden="true" />,
      label: 'Offline',
    },
    UNKNOWN: {
      color: 'status-badge--unknown',
      icon: <AlertCircle size={12} aria-hidden="true" />,
      label: 'Unknown',
    },
  };
  const c = cfg[status] ?? cfg['UNKNOWN'];
  return (
    <span className={`status-badge ${c.color}`}>
      {c.icon}
      {c.label}
    </span>
  );
};

// ─── Discovery Status Bar ────────────────────────────────────────────────────

const DiscoveryStatusBar: React.FC<{
  ds: DiscoveryStatus | null;
  onScan: () => void;
  scanning: boolean;
}> = ({ ds, onScan, scanning }) => {
  const isScanning = scanning || ds?.status === 'SCANNING';
  const isUnavailable = ds?.status === 'UNAVAILABLE' || ds?.status === 'ERROR';

  return (
    <div className="devices-status-bar">
      <div className="devices-status-bar__left">
        {isScanning ? (
          <span className="devices-status-bar__scanning">
            <Loader2 size={14} className="spin" />
            Scanning {ds?.subnet ?? '…'}
          </span>
        ) : isUnavailable ? (
          <span className="devices-status-bar__error">
            <AlertCircle size={14} />
            Discovery {ds?.status?.toLowerCase()}
          </span>
        ) : (
          <span className="devices-status-bar__idle">
            <CheckCircle2 size={14} />
            {ds?.subnet ? `Subnet: ${ds.subnet}` : 'Awaiting first scan'}
            {ds?.interface ? ` · ${ds.interface}` : ''}
          </span>
        )}

        {ds?.limitation && (
          <span className="devices-status-bar__note">
            <Info size={12} aria-hidden="true" /> {ds.limitation}
          </span>
        )}
      </div>

      <div className="devices-status-bar__right">
        {ds?.last_scan_duration_seconds != null && (
          <span className="devices-meta">
            <Clock size={12} />
            Last scan: {ds.last_scan_duration_seconds.toFixed(1)}s
            {ds.devices_found_last_scan != null ? ` · ${ds.devices_found_last_scan} found` : ''}
          </span>
        )}
        <span className="devices-meta">
          Method: {ds?.discovery_method ?? 'arp_table+icmp_sweep'}
        </span>
        <button
          className="btn-rescan"
          onClick={onScan}
          disabled={isScanning}
          id="devices-rescan-btn"
        >
          <RefreshCw size={14} className={isScanning ? 'spin' : ''} aria-hidden="true" />
          {isScanning ? 'Scanning…' : 'Scan network'}
        </button>
      </div>
    </div>
  );
};

// ─── Device details (slide-over body) ────────────────────────────────────────

const DeviceDetails: React.FC<{ device: DeviceItem }> = ({ device }) => (
  <dl className="detail-list" style={{ marginTop: 0 }}>
    <dt>Status</dt>
    <dd><StatusBadge status={device.status} /></dd>
    <dt>IP address</dt>
    <dd className="mono">{device.ip_address}</dd>
    <dt>MAC address</dt>
    <dd className="mono">{formatMac(device.mac_address)}</dd>
    <dt>Hostname</dt>
    <dd>{formatHostname(device.hostname)}</dd>
    <dt>Interface</dt>
    <dd className="mono">{device.interface_name}</dd>
    <dt>First seen</dt>
    <dd>{device.first_seen_utc} ({formatRelativeTime(device.first_seen)})</dd>
    <dt>Last seen</dt>
    <dd>{device.last_seen_utc} ({formatRelativeTime(device.last_seen)})</dd>
    <dt>Missed scans</dt>
    <dd className="mono">{device.missed_scan_count}</dd>
    <dt>Record ID</dt>
    <dd className="mono">{device.id}</dd>
  </dl>
);

// ─── Sort helper ─────────────────────────────────────────────────────────────

type SortKey = 'status' | 'ip_address' | 'hostname' | 'last_seen' | 'interface_name';

function sortDevices(
  items: DeviceItem[],
  key: SortKey,
  dir: 'asc' | 'desc'
): DeviceItem[] {
  return [...items].sort((a, b) => {
    let av: string | number;
    let bv: string | number;
    switch (key) {
      case 'last_seen':
        av = a.last_seen;
        bv = b.last_seen;
        break;
      case 'hostname':
        av = formatHostname(a.hostname).toLowerCase();
        bv = formatHostname(b.hostname).toLowerCase();
        break;
      default:
        av = (a[key] ?? '').toString().toLowerCase();
        bv = (b[key] ?? '').toString().toLowerCase();
    }
    if (av < bv) return dir === 'asc' ? -1 : 1;
    if (av > bv) return dir === 'asc' ? 1 : -1;
    return 0;
  });
}

// ─── Main Page ───────────────────────────────────────────────────────────────

export const DevicesPage: React.FC<DevicesPageProps> = ({ deviceSummary, onOpenAuth }) => {
  const [scanning, setScanning] = useState(false);
  const [starting, setStarting] = useState(false);
  const [scanNotice, setScanNotice] = useState<string | null>(null);

  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState<'ALL' | 'ONLINE' | 'OFFLINE'>('ALL');
  const [sortKey, setSortKey] = useState<SortKey>('last_seen');
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('desc');
  const [selectedDevice, setSelectedDevice] = useState<DeviceItem | null>(null);

  // Follow a running scan closely, otherwise just keep up.
  const refreshMs = scanning ? 2_000 : 10_000;
  const params = new URLSearchParams({ limit: '500' });
  if (statusFilter !== 'ALL') params.append('status', statusFilter);
  if (search) params.append('search', search);
  const list = useApiData<DeviceListResponse>(`/api/devices?${params}`, 'devices', refreshMs);
  const discovery = useApiData<DiscoveryStatus>('/api/devices/discovery/status', 'discovery status', refreshMs);
  const devices = list.data?.items ?? [];
  const totalKnown = list.data?.total ?? 0;
  const loadError = list.error;
  const isLoading = (list.data === null && loadError === null) || (list.isOutdated && devices.length === 0);
  const discoveryStatus = discovery.data;

  // Each new status answer says whether the scan we started has finished.
  const [seenStatus, setSeenStatus] = useState(discoveryStatus);
  if (seenStatus !== discoveryStatus) {
    setSeenStatus(discoveryStatus);
    if (scanning && discoveryStatus?.status !== 'SCANNING') setScanning(false);
  }

  // ── Manual scan ──
  const handleScan = async () => {
    if (starting || scanning || discoveryStatus?.status === 'SCANNING') return;
    setScanNotice(null);
    setStarting(true);
    try {
      const res = await apiFetch('/api/devices/scan', { method: 'POST' });
      if (res.status === 401) {
        setScanNotice('Sign in to start a scan.');
        return;
      }
      if (res.status === 429) {
        const wait = Number(res.headers.get('Retry-After')) || null;
        setScanNotice(wait ? `A scan ran recently. Scan again in ${wait} s.` : 'A scan ran recently. Wait a minute, then scan again.');
        return;
      }
      if (!res.ok) {
        setScanNotice(`The scan didn't start (the backend answered ${res.status}). Try again.`);
        return;
      }
      setScanning(true);
    } catch (err) {
      setScanNotice(
        isTimeout(err)
          ? "The backend didn't answer in time. The scan may have started anyway; check the status above."
          : "Can't reach the backend, so the scan didn't start."
      );
    } finally {
      setStarting(false);
    }
  };

  // ── Sort & filter ──
  const sorted = sortDevices(devices, sortKey, sortDir);
  // Counts come from the live summary (whole inventory), never from the
  // filtered list, so they don't change when a filter is applied.
  const knownCount = deviceSummary?.known ?? null;
  const onlineTotal = deviceSummary?.online ?? null;
  const filtersActive = search !== '' || statusFilter !== 'ALL';
  const clearFilters = () => { setSearch(''); setStatusFilter('ALL'); };

  const toggleSort = (key: SortKey) => {
    if (sortKey === key) setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'));
    else { setSortKey(key); setSortDir('asc'); }
  };

  const sortProps = (key: SortKey) => ({
    active: sortKey === key,
    dir: sortDir,
    onSort: () => toggleSort(key),
  });

  return (
    <div className="page-container">
      <PageHeader
        icon={Wifi}
        title="Devices"
        subtitle={
          knownCount != null && onlineTotal != null
            ? `${onlineTotal} online of ${knownCount} known on the local network. Discovery is ${deviceSummary!.discovery_status.toLowerCase()}.`
            : 'Devices seen on the local network by ARP and ICMP discovery.'
        }
      />

      <DiscoveryStatusBar
        ds={discoveryStatus}
        onScan={handleScan}
        scanning={scanning || starting}
      />

      {scanNotice && (
        <div className="noc-notice tone-warning" role="status">
          <AlertCircle size={14} aria-hidden="true" />
          <span>{scanNotice}</span>
          {scanNotice.startsWith('Sign in') && (
            <button type="button" className="noc-btn-secondary" onClick={onOpenAuth}>Sign in</button>
          )}
        </div>
      )}

      {(discoveryStatus?.status === 'UNAVAILABLE' || discoveryStatus?.status === 'ERROR') && (
        <div className="devices-alert-banner" role="status">
          <AlertCircle size={16} aria-hidden="true" />
          <div>
            <strong>Discovery {discoveryStatus.status.toLowerCase()}:</strong>{' '}
            {discoveryStatus.error ?? discoveryStatus.limitation ?? 'No reason reported.'}
            <br />
            <span className="devices-alert-sub">
              Telemetry, alerts and latency keep working without discovery.
            </span>
          </div>
        </div>
      )}

      <div className="noc-card noc-filter-bar" role="search" aria-label="Filter devices">
        <div className="noc-filter-bar__group" style={{ flex: '1 1 240px' }}>
          <label className="noc-filter-bar__label" htmlFor="devices-search">Search</label>
          <div className="noc-input-icon">
            <Search size={14} aria-hidden="true" />
            <input
              id="devices-search"
              type="text"
              className="devices-search-input"
              placeholder="IP, MAC or hostname"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              style={search ? { paddingRight: '44px' } : undefined}
            />
            {search && (
              <span style={{ position: 'absolute', right: 2 }}>
                <Tooltip label="Clear search" alignEnd>
                  <button type="button" className="search-clear noc-btn-icon" onClick={() => setSearch('')} aria-label="Clear search">
                    <X size={14} aria-hidden="true" />
                  </button>
                </Tooltip>
              </span>
            )}
          </div>
        </div>

        <div className="noc-filter-bar__group">
          <span className="noc-filter-bar__label" id="devices-status-label">Status</span>
          <div className="seg" role="group" aria-labelledby="devices-status-label">
            {(['ALL', 'ONLINE', 'OFFLINE'] as const).map((s) => (
              <button
                key={s}
                type="button"
                className="seg__btn"
                aria-pressed={statusFilter === s}
                onClick={() => setStatusFilter(s)}
                id={`devices-filter-${s.toLowerCase()}`}
              >
                {s === 'ALL'
                  ? `All${knownCount != null ? ` (${knownCount})` : ''}`
                  : s === 'ONLINE'
                    ? `Online${onlineTotal != null ? ` (${onlineTotal})` : ''}`
                    : 'Offline'}
              </button>
            ))}
          </div>
        </div>
      </div>

      {loadError && list.data && (
        <div className="noc-notice tone-critical" role="alert">
          <AlertCircle size={14} aria-hidden="true" />
          <span>{loadError.title}. Showing the last list that loaded.</span>
        </div>
      )}

      <div className="table-wrapper" aria-busy={list.isOutdated}>
        {isLoading ? (
          <div className="noc-state" aria-busy="true">
            <span className="noc-skeleton" style={{ width: '60%' }} />
            <span className="noc-skeleton" style={{ width: '80%' }} />
            <span className="noc-skeleton" style={{ width: '70%' }} />
            <span className="sr-only">Loading devices…</span>
          </div>
        ) : loadError && !list.data ? (
          <LoadFailure error={loadError} onRetry={list.refresh} onSignIn={onOpenAuth} />
        ) : sorted.length === 0 && filtersActive ? (
          <StateMessage
            icon={SearchX}
            title="No devices match these filters"
            body="Other devices may be listed under a different status or name."
            actions={
              <button type="button" className="noc-btn-secondary" onClick={clearFilters}>
                Clear all filters
              </button>
            }
          />
        ) : sorted.length === 0 ? (
          <StateMessage
            icon={Monitor}
            title="No devices discovered yet"
            body="Discovery runs in the background. Scan now to look for devices on this subnet."
            actions={
              <button type="button" className="noc-btn-primary" onClick={handleScan} disabled={scanning || starting}>
                <RefreshCw size={14} aria-hidden="true" /> Scan network
              </button>
            }
          />
        ) : (
          <div className="noc-table-scroll">
          <table className="devices-table" id="devices-table">
            <thead>
              <tr>
                <SortableTh label="Status" {...sortProps('status')} />
                <SortableTh label="Device" {...sortProps('hostname')} />
                <SortableTh label="IP address" {...sortProps('ip_address')} />
                <th>MAC address</th>
                <SortableTh label="Interface" {...sortProps('interface_name')} />
                <SortableTh label="Last seen" {...sortProps('last_seen')} />
              </tr>
            </thead>
            <tbody>
              {sorted.map((d) => (
                <tr
                  key={d.id}
                  className={`noc-row-clickable devices-row devices-row--${d.status.toLowerCase()}${
                    selectedDevice?.id === d.id ? ' devices-row--selected' : ''
                  }`}
                  tabIndex={0}
                  aria-label={`Inspect device ${formatHostname(d.hostname)} at ${d.ip_address}`}
                  onClick={() => setSelectedDevice(d)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      setSelectedDevice(d);
                    }
                  }}
                  id={`device-row-${d.id}`}
                >
                  <td>
                    <StatusBadge status={d.status} />
                  </td>
                  <td className="device-name-cell">
                    <Monitor size={14} className={`device-icon device-icon--${d.status.toLowerCase()}`} aria-hidden="true" />
                    <span className={!d.hostname ? 'text-muted' : ''}>
                      {formatHostname(d.hostname)}
                    </span>
                  </td>
                  <td className="mono">{d.ip_address}</td>
                  <td className="mono text-muted-sm">{formatMac(d.mac_address)}</td>
                  <td className="mono">{d.interface_name}</td>
                  <td className="text-muted-sm">{formatRelativeTime(d.last_seen)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        )}
      </div>

      {sorted.length > 0 && (
        <p className="table-footer">
          Showing {sorted.length} of {totalKnown} device{totalKnown !== 1 ? 's' : ''}
          {search ? ` · filtered by "${search}"` : ''}
        </p>
      )}

      <SlideOver
        open={selectedDevice !== null}
        onClose={() => setSelectedDevice(null)}
        title={selectedDevice ? formatHostname(selectedDevice.hostname) : ''}
        badge={selectedDevice ? <StatusBadge status={selectedDevice.status} /> : null}
        footer={
          <button type="button" className="noc-btn-secondary" onClick={() => setSelectedDevice(null)}>
            Close
          </button>
        }
      >
        {selectedDevice && <DeviceDetails device={selectedDevice} />}
      </SlideOver>
    </div>
  );
};
