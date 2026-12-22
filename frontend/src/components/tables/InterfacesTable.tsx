import React from 'react';
import type { InterfaceInfo, InterfaceThroughput } from '../../types/telemetry';
import { CheckCircle2, XCircle } from 'lucide-react';
import { formatBytes, formatRate } from '../../utils/formatters';

interface InterfacesTableProps {
  interfaces: InterfaceInfo[];
  throughputList?: InterfaceThroughput[];
  /** False until the first sample arrives (or while signed out). */
  hasData: boolean;
  isOffline?: boolean;
}

/** Every adapter once: status, addresses, live rates and totals since the adapter started. */
export const InterfacesTable: React.FC<InterfacesTableProps> = ({
  interfaces,
  throughputList = [],
  hasData,
  isOffline = false,
}) => {
  const throughput = new Map(throughputList.map(item => [item.name, item]));

  return (
    <section className={`noc-panel${isOffline ? ' is-stale' : ''}`} aria-labelledby="adapters-title">
      <div className="noc-panel-header">
        <div className="noc-panel-title-group">
          <h2 className="noc-panel-title" id="adapters-title">Network adapters</h2>
          <span className="noc-panel-subtitle">
            Addresses, live rates and totals since each adapter started{isOffline ? '. Last known values' : ''}
          </span>
        </div>
        {hasData && <span className="noc-panel-meta mono">{interfaces.length} found</span>}
      </div>

      {!hasData ? (
        <div className="noc-empty-state">
          <span className="noc-empty-title">No adapter data yet</span>
          <span className="noc-empty-desc">Adapters appear with the first live sample. Sign in if the banner asks you to.</span>
        </div>
      ) : interfaces.length === 0 ? (
        <div className="noc-empty-state">
          <span className="noc-empty-title">No network adapters found</span>
          <span className="noc-empty-desc">The backend reported no adapters on this host.</span>
        </div>
      ) : (
        <div className="noc-table-wrap">
          <table className="noc-table noc-table--adapters">
            <thead>
              <tr>
                <th>Status</th>
                <th>Adapter</th>
                <th>IPv4 address</th>
                <th>MAC address</th>
                <th>Link speed</th>
                <th>Download</th>
                <th>Upload</th>
                <th>Received</th>
                <th>Sent</th>
              </tr>
            </thead>
            <tbody>
              {interfaces.map(iface => {
                const tp = throughput.get(iface.name);
                const ipv4 = iface.addresses.find(a => a.family === 'IPv4')?.address || '—';
                const mac = iface.addresses.find(a => a.family === 'MAC')?.address || '—';
                const up = iface.is_up;
                return (
                  <tr key={iface.name} className={up ? '' : 'row-down'}>
                    <td>
                      {up ? (
                        <span className="noc-tag-live"><CheckCircle2 size={12} aria-hidden="true" /> Up</span>
                      ) : (
                        <span className="noc-tag-down"><XCircle size={12} aria-hidden="true" /> Down</span>
                      )}
                    </td>
                    <td className="text-main">{iface.name}</td>
                    <td className="mono">{ipv4}</td>
                    <td className="mono text-muted">{mac}</td>
                    <td className="mono text-muted">{iface.speed_mbps && iface.speed_mbps > 0 ? formatRate(iface.speed_mbps) : '—'}</td>
                    <td className="mono color-dl">{up ? formatRate(tp?.download_mbps) : '—'}</td>
                    <td className="mono color-ul">{up ? formatRate(tp?.upload_mbps) : '—'}</td>
                    <td className="mono text-muted">{tp ? formatBytes(tp.bytes_recv) : '—'}</td>
                    <td className="mono text-muted">{tp ? formatBytes(tp.bytes_sent) : '—'}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
};
