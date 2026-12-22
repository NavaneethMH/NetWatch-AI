import React from 'react';
import { ArrowRight } from 'lucide-react';
import type { ConnectionSummary, DeviceSummary, NetworkTotals, ProtocolSummary } from '../../types/telemetry';
import type { ActivePage } from '../../types/telemetry';
import { pageHref } from '../../hooks/useHashRoute';
import { formatBytes } from '../../utils/formatters';

interface NetworkGlanceProps {
  activeInterface: string | null;
  adapterCount: number | null;
  totals: NetworkTotals | null | undefined;
  devices: DeviceSummary | null;
  connections: ConnectionSummary | null;
  protocols: ProtocolSummary | null;
  isOffline: boolean;
}

const Row: React.FC<{ label: string; page: ActivePage; children: React.ReactNode }> = ({ label, page, children }) => (
  <div className="glance__row">
    <dt>{label}</dt>
    <dd>
      <span className="mono">{children}</span>
      <a className="noc-link" href={pageHref(page)} aria-label={`Open ${label.toLowerCase()}`}>
        <ArrowRight size={12} aria-hidden="true" />
      </a>
    </dd>
  </div>
);

/** The network facts an operator checks first, each one step from its own page. */
export const NetworkGlance: React.FC<NetworkGlanceProps> = ({
  activeInterface, adapterCount, totals, devices, connections, protocols, isOffline,
}) => {
  const drops = totals ? totals.dropin + totals.dropout + totals.errin + totals.errout : null;
  return (
    <section className={`noc-card glance${isOffline ? ' is-stale' : ''}`} aria-labelledby="glance-title">
      <div className="noc-card-header">
        <h2 className="noc-card-title" id="glance-title">Network at a glance</h2>
        {isOffline && <span className="glance__note">Last known values</span>}
      </div>
      <dl className="glance__list">
        <Row label="Active adapter" page="interfaces">
          {activeInterface ?? '—'}{adapterCount ? ` (${adapterCount} adapters)` : ''}
        </Row>
        <Row label="Devices online" page="devices">
          {devices ? `${devices.online} of ${devices.known} known` : '—'}
        </Row>
        <Row label="Open connections" page="connections">
          {connections ? `${connections.total} (${connections.established} established)` : '—'}
        </Row>
        <Row label="Packet rate" page="protocols">
          {protocols?.status === 'LIVE' ? `${Math.round(protocols.pps)} packets/s` : '—'}
        </Row>
        <Row label="Received / sent since start" page="network">
          {totals ? `${formatBytes(totals.bytes_recv)} / ${formatBytes(totals.bytes_sent)}` : '—'}
        </Row>
        <Row label="Drops and errors" page="network">
          {drops === null ? '—' : drops.toLocaleString()}
        </Row>
      </dl>
    </section>
  );
};
