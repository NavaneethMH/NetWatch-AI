import React, { useState, useEffect, useCallback } from 'react';
import { apiUrl } from '../utils/api';
import { getAuthHeaders } from '../utils/auth';
import { Activity, AlertCircle, AlertTriangle, KeyRound, Layers, PieChart, RefreshCw, ShieldCheck } from 'lucide-react';
import { describeLoadError, readJsonOrThrow } from '../utils/loadError';
import type { LoadError } from '../utils/loadError';
import { PageHeader } from '../components/ui/PageHeader';
import { StateMessage } from '../components/ui/StateMessage';
import type { 
  ProtocolSummary, 
  ProtocolWindowMetric, 
  ProtocolHistoryResponse 
} from '../types/telemetry';
import '../devices.css';
import '../connections.css';
import '../protocols.css';

interface ProtocolsPageProps {
  protocolSummary?: ProtocolSummary | null;
  onOpenAuth: () => void;
}

/** LIVE / WARMING_UP / PERMISSION_REQUIRED → "Live" / "Warming up" / "Permission required". */
function humanStatus(raw: string): string {
  const t = raw.replace(/_/g, ' ').toLowerCase();
  return t.charAt(0).toUpperCase() + t.slice(1);
}

export const ProtocolsPage: React.FC<ProtocolsPageProps> = ({ protocolSummary, onOpenAuth }) => {
  const [currentMetric, setCurrentMetric] = useState<ProtocolWindowMetric | null>(null);
  const [history, setHistory] = useState<ProtocolWindowMetric[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<LoadError | null>(null);

  const fetchProtocolData = useCallback(async () => {
    try {
      setLoading(true);
      setError(null);
      const headers = getAuthHeaders();
      const [curRes, histRes] = await Promise.all([
        fetch(apiUrl('/api/protocols/current'), { headers, credentials: 'include' }),
        fetch(apiUrl('/api/protocols/history?limit=30'), { headers, credentials: 'include' })
      ]);

      const cur = await readJsonOrThrow<ProtocolWindowMetric>(curRes);
      const hist = await readJsonOrThrow<ProtocolHistoryResponse>(histRes);
      setCurrentMetric(cur);
      setHistory(hist.items);
    } catch (err) {
      setError(describeLoadError(err, 'protocol statistics'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchProtocolData();
  }, [fetchProtocolData]);

  // Periodic refresh every 4 seconds
  useEffect(() => {
    const timer = setInterval(() => {
      fetchProtocolData();
    }, 4000);
    return () => clearInterval(timer);
  }, [fetchProtocolData]);

  const activeStatus = protocolSummary?.status || currentMetric?.status || 'WARMING_UP';
  const isLive = activeStatus === 'LIVE';
  const isPermRequired = activeStatus === 'PERMISSION_REQUIRED';

  // Transport distribution (Mutually exclusive: TCP + UDP + ICMP + Other = 100%)
  const totalTransport = (currentMetric?.total_packets ?? 0);
  const tcpPct = totalTransport > 0 ? ((currentMetric?.tcp_packets ?? 0) / totalTransport) * 100 : 0;
  const udpPct = totalTransport > 0 ? ((currentMetric?.udp_packets ?? 0) / totalTransport) * 100 : 0;
  const icmpPct = totalTransport > 0 ? ((currentMetric?.icmp_packets ?? 0) / totalTransport) * 100 : 0;
  const otherPct = totalTransport > 0 ? ((currentMetric?.other_transport_packets ?? 0) / totalTransport) * 100 : 0;

  // Network layer breakdown
  const ipv4Count = currentMetric?.ipv4_packets ?? 0;
  const ipv6Count = currentMetric?.ipv6_packets ?? 0;
  const otherNetCount = currentMetric?.other_network_packets ?? 0;
  const totalNet = ipv4Count + ipv6Count + otherNetCount;
  const ipv4Pct = totalNet > 0 ? (ipv4Count / totalNet) * 100 : 0;
  const ipv6Pct = totalNet > 0 ? (ipv6Count / totalNet) * 100 : 0;

  return (
    <div className="page-container">
      <PageHeader
        icon={Activity}
        title="Protocols"
        subtitle="Layer 3 and 4 packet counts from live capture, in 2-second windows. Refreshes every 4 seconds."
        actions={
          <button
            type="button"
            onClick={() => fetchProtocolData()}
            className="noc-btn-secondary"
            disabled={loading}
          >
            <RefreshCw size={14} className={loading ? 'spin' : ''} aria-hidden="true" />
            Refresh protocols
          </button>
        }
      />

      {error && !currentMetric ? (
        <div className="noc-card">
          <StateMessage
            icon={error.needsSignIn ? KeyRound : AlertCircle}
            tone={error.needsSignIn ? 'info' : 'critical'}
            title={error.title}
            body={error.body}
            details={error.needsSignIn ? undefined : error.details}
            actions={
              error.needsSignIn ? (
                <button type="button" className="noc-btn-primary" onClick={onOpenAuth}>
                  <KeyRound size={14} aria-hidden="true" /> Sign in
                </button>
              ) : (
                <button type="button" className="noc-btn-secondary" onClick={() => fetchProtocolData()}>
                  <RefreshCw size={14} aria-hidden="true" /> Try again
                </button>
              )
            }
          />
        </div>
      ) : !currentMetric ? (
        <div className="noc-card noc-state" aria-busy="true">
          <span className="noc-skeleton" style={{ width: '60%' }} />
          <span className="noc-skeleton" style={{ width: '80%' }} />
          <span className="sr-only">Loading protocol statistics…</span>
        </div>
      ) : (
      <>
      {error && (
        <div className="noc-notice tone-critical" role="alert">
          <AlertCircle size={14} aria-hidden="true" />
          <span>{error.title}. Showing the last window that loaded.</span>
        </div>
      )}

      {/* 2. Permission Banner if degraded */}
      {isPermRequired && (
        <div className="perm-warning-banner">
          <AlertTriangle size={20} className="perm-warning-icon" aria-hidden="true" />
          <div>
            <h4 className="perm-warning-title">Packet capture needs administrator rights or Npcap</h4>
            <p className="perm-warning-text">
              Start the backend from an Administrator terminal, or install Npcap with WinPcap compatibility, to see live protocol counts.
              Throughput, interfaces, latency, alerts, device discovery and connections keep working without it.
            </p>
          </div>
        </div>
      )}

      {/* 3. KPI Bar */}
      <div className="conn-kpi-bar">
        <div className="conn-kpi-card">
          <span className="conn-kpi-label">Capture</span>
          <span className="conn-kpi-val" style={{ color: isLive ? 'var(--status-live)' : 'var(--status-warning)' }}>
            {humanStatus(activeStatus)}
          </span>
        </div>
        <div className="conn-kpi-card">
          <span className="conn-kpi-label">Packet rate</span>
          <span className="conn-kpi-val mono">
            {isLive ? `${currentMetric?.packets_per_second ?? 0} pps` : '—'}
          </span>
        </div>
        <div className="conn-kpi-card">
          <span className="conn-kpi-label">Throughput</span>
          <span className="conn-kpi-val mono">
            {isLive ? `${Math.round(((currentMetric?.bytes_per_second ?? 0) * 8) / 1000)} kbps` : '—'}
          </span>
        </div>
        <div className="conn-kpi-card">
          <span className="conn-kpi-label">Average packet size</span>
          <span className="conn-kpi-val mono">
            {isLive ? `${currentMetric?.avg_packet_size ?? 0} B` : '—'}
          </span>
        </div>
        <div className="conn-kpi-card">
          <span className="conn-kpi-label">Interface</span>
          <span className="conn-kpi-val mono">
            {protocolSummary?.interface || currentMetric?.interface || '—'}
          </span>
        </div>
      </div>

      {/* 4. Distribution Grid */}
      <div className="protocols-grid">
        {/* Card 1: Transport Protocols (Mutually exclusive 100%) */}
        <div className="protocol-card">
          <div className="protocol-card-title">
            <span>Transport protocols</span>
            <PieChart size={16} aria-hidden="true" style={{ color: 'var(--text-muted)' }} />
          </div>

          <div className="distribution-bar-track" aria-hidden="true">
            <div className="dist-segment dist-segment--tcp" style={{ width: `${tcpPct}%` }} />
            <div className="dist-segment dist-segment--udp" style={{ width: `${udpPct}%` }} />
            <div className="dist-segment dist-segment--icmp" style={{ width: `${icmpPct}%` }} />
            <div className="dist-segment dist-segment--other" style={{ width: `${otherPct}%` }} />
          </div>

          <div className="protocol-legend-list">
            <div className="protocol-legend-item">
              <div className="protocol-legend-left">
                <span className="legend-color-dot" style={{ background: 'var(--accent-cyan)' }} />
                <span>TCP</span>
              </div>
              <span className="mono">{currentMetric?.tcp_packets ?? 0} ({tcpPct.toFixed(1)}%)</span>
            </div>
            <div className="protocol-legend-item">
              <div className="protocol-legend-left">
                <span className="legend-color-dot" style={{ background: 'var(--status-warning)' }} />
                <span>UDP</span>
              </div>
              <span className="mono">{currentMetric?.udp_packets ?? 0} ({udpPct.toFixed(1)}%)</span>
            </div>
            <div className="protocol-legend-item">
              <div className="protocol-legend-left">
                <span className="legend-color-dot" style={{ background: '#a855f7' }} />
                <span>ICMP</span>
              </div>
              <span className="mono">{currentMetric?.icmp_packets ?? 0} ({icmpPct.toFixed(1)}%)</span>
            </div>
            <div className="protocol-legend-item">
              <div className="protocol-legend-left">
                <span className="legend-color-dot" style={{ background: '#64748b' }} />
                <span>Other transport</span>
              </div>
              <span className="mono">{currentMetric?.other_transport_packets ?? 0} ({otherPct.toFixed(1)}%)</span>
            </div>
          </div>

          {/* DNS Subset Note */}
          <div style={{ marginTop: 'auto', paddingTop: '10px', borderTop: '1px solid var(--border-subtle)', fontSize: '12px', color: 'var(--text-muted)', display: 'flex', justifyContent: 'space-between' }}>
            <span>DNS on port 53 (included in UDP and TCP)</span>
            <span className="mono" style={{ color: '#38bdf8' }}>{currentMetric?.dns_packets ?? 0} packets</span>
          </div>
        </div>

        {/* Card 2: Network Layer Breakdown (IPv4 vs IPv6) */}
        <div className="protocol-card">
          <div className="protocol-card-title">
            <span>IP version</span>
            <Layers size={16} aria-hidden="true" style={{ color: 'var(--text-muted)' }} />
          </div>

          <div className="distribution-bar-track" aria-hidden="true">
            <div className="dist-segment dist-segment--ipv4" style={{ width: `${ipv4Pct}%` }} />
            <div className="dist-segment dist-segment--ipv6" style={{ width: `${ipv6Pct}%` }} />
          </div>

          <div className="protocol-legend-list">
            <div className="protocol-legend-item">
              <div className="protocol-legend-left">
                <span className="legend-color-dot" style={{ background: '#3b82f6' }} />
                <span>IPv4</span>
              </div>
              <span className="mono">{ipv4Count} ({ipv4Pct.toFixed(1)}%)</span>
            </div>
            <div className="protocol-legend-item">
              <div className="protocol-legend-left">
                <span className="legend-color-dot" style={{ background: '#10b981' }} />
                <span>IPv6</span>
              </div>
              <span className="mono">{ipv6Count} ({ipv6Pct.toFixed(1)}%)</span>
            </div>
            <div className="protocol-legend-item">
              <div className="protocol-legend-left">
                <span className="legend-color-dot" style={{ background: '#64748b' }} />
                <span>Non-IP</span>
              </div>
              <span className="mono">{otherNetCount}</span>
            </div>
          </div>

          <div style={{ marginTop: 'auto', paddingTop: '10px', borderTop: '1px solid var(--border-subtle)', fontSize: '12px', color: 'var(--text-muted)' }}>
            <span>Window length: {currentMetric?.window_duration_seconds ?? '—'} s</span>
          </div>
        </div>
      </div>

      {/* 5. Historical Table */}
      <div className="connections-table-container">
        <div className="noc-table-scroll" style={{ maxHeight: '320px' }}>
        <table className="connections-table">
          <thead>
            <tr>
              <th>Time (UTC)</th>
              <th>Status</th>
              <th>Packets</th>
              <th>PPS</th>
              <th>TCP</th>
              <th>UDP</th>
              <th>ICMP</th>
              <th>DNS</th>
              <th>IPv4</th>
              <th>IPv6</th>
              <th>Non-IP</th>
            </tr>
          </thead>
          <tbody>
            {history.map(w => (
              <tr key={w.window_id}>
                <td className="mono">{w.timestamp_utc}</td>
                <td>
                  <span className={`state-badge ${w.status === 'LIVE' ? 'state-badge--established' : 'state-badge--timewait'}`}>
                    {humanStatus(w.status)}
                  </span>
                </td>
                <td className="mono">{w.total_packets}</td>
                <td className="mono">{w.packets_per_second}</td>
                <td className="mono" style={{ color: 'var(--accent-cyan)' }}>{w.tcp_packets}</td>
                <td className="mono" style={{ color: 'var(--status-warning)' }}>{w.udp_packets}</td>
                <td className="mono" style={{ color: '#a855f7' }}>{w.icmp_packets}</td>
                <td className="mono" style={{ color: '#38bdf8' }}>{w.dns_packets}</td>
                <td className="mono text-muted">{w.ipv4_packets}</td>
                <td className="mono text-muted">{w.ipv6_packets}</td>
                <td className="mono text-dim">{w.non_ip_packets ?? 0}</td>
              </tr>
            ))}
            {history.length === 0 && (
              <tr>
                <td colSpan={11} style={{ textAlign: 'center', color: 'var(--text-muted)', padding: '20px' }}>
                  No capture windows recorded yet. They appear every 2 seconds once capture is live.
                </td>
              </tr>
            )}
          </tbody>
        </table>
        </div>
      </div>
      </>
      )}

      {/* Footer Notice */}
      <div className="conn-footer">
        <span className="conn-footer__note">
          <ShieldCheck size={14} aria-hidden="true" />
          Packet headers and counters only. Payloads are never inspected or stored.
        </span>
      </div>
    </div>
  );
};
