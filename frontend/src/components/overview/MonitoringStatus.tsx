import React from 'react';
import { AlertTriangle, CheckCircle2, Clock, HelpCircle, XCircle } from 'lucide-react';
import type {
  ConnectionState,
  ConnectionSummary,
  DeviceSummary,
  LatencySnapshot,
  NetworkThroughput,
  ProtocolSummary,
} from '../../types/telemetry';

type Tone = 'ok' | 'warning' | 'critical' | 'info' | 'muted';

interface Item {
  name: string;
  tone: Tone;
  state: string;
}

const ICON: Record<Tone, React.ElementType> = {
  ok: CheckCircle2,
  warning: AlertTriangle,
  critical: XCircle,
  info: Clock,
  muted: HelpCircle,
};

interface MonitoringStatusProps {
  connState: ConnectionState;
  isOffline: boolean;
  storageOk: boolean;
  network: NetworkThroughput | null;
  latency: LatencySnapshot | null;
  connections: ConnectionSummary | null;
  protocols: ProtocolSummary | null;
  devices: DeviceSummary | null;
}

function streamItem(connState: ConnectionState): Item {
  switch (connState) {
    case 'LIVE': return { name: 'Live updates', tone: 'ok', state: 'Live' };
    case 'DELAYED': return { name: 'Live updates', tone: 'warning', state: 'Delayed' };
    case 'CONNECTING': return { name: 'Live updates', tone: 'info', state: 'Connecting' };
    default: return { name: 'Live updates', tone: 'critical', state: 'Not receiving' };
  }
}

/** Each collector's own state, from fields the live stream already sends. */
function collectorItems(p: MonitoringStatusProps): Item[] {
  const unknown = (name: string): Item => ({ name, tone: 'muted', state: 'Unknown' });
  if (p.isOffline) {
    return ['Storage', 'Network counters', 'Latency probe', 'Connections', 'Packet capture', 'Device discovery'].map(unknown);
  }

  const network: Item = !p.network ? unknown('Network counters')
    : p.network.status === 'LIVE' ? { name: 'Network counters', tone: 'ok', state: 'Reading' }
    : p.network.status === 'STALE' ? { name: 'Network counters', tone: 'critical', state: 'Not reading' }
    : { name: 'Network counters', tone: 'info', state: p.network.status === 'RESET' ? 'Counters reset' : 'Warming up' };

  const l = p.latency;
  const latency: Item = !l ? unknown('Latency probe')
    : l.is_stale ? { name: 'Latency probe', tone: 'warning', state: 'Out of date' }
    : l.status === 'LIVE' ? { name: 'Latency probe', tone: 'ok', state: 'Reachable' }
    : l.status === 'PARTIAL' ? { name: 'Latency probe', tone: 'warning', state: 'Some loss' }
    : l.status === 'UNREACHABLE' ? { name: 'Latency probe', tone: 'critical', state: 'Unreachable' }
    : l.status === 'ERROR' ? { name: 'Latency probe', tone: 'critical', state: 'Failing' }
    : { name: 'Latency probe', tone: 'info', state: 'Warming up' };

  const c = p.connections;
  const connections: Item = !c ? unknown('Connections')
    : c.status === 'STALE' ? { name: 'Connections', tone: 'critical', state: 'Scans failing' }
    : c.status === 'WARMING_UP' ? { name: 'Connections', tone: 'info', state: 'Warming up' }
    : { name: 'Connections', tone: 'ok', state: 'Scanning' };

  const pr = p.protocols?.status;
  const capture: Item = !pr ? unknown('Packet capture')
    : pr === 'LIVE' ? { name: 'Packet capture', tone: 'ok', state: 'Capturing' }
    : pr === 'PERMISSION_REQUIRED' ? { name: 'Packet capture', tone: 'warning', state: 'Needs administrator rights' }
    : pr === 'WARMING_UP' ? { name: 'Packet capture', tone: 'info', state: 'Warming up' }
    : pr === 'STOPPED' ? { name: 'Packet capture', tone: 'muted', state: 'Stopped' }
    : { name: 'Packet capture', tone: 'critical', state: pr === 'INTERFACE_UNAVAILABLE' ? 'No adapter' : pr === 'STALE' ? 'Not delivering' : 'Failing' };

  const d = p.devices?.discovery_status;
  const discovery: Item = !d ? unknown('Device discovery')
    : d === 'IDLE' ? { name: 'Device discovery', tone: 'ok', state: 'Idle' }
    : d === 'SCANNING' ? { name: 'Device discovery', tone: 'info', state: 'Scanning' }
    : { name: 'Device discovery', tone: d === 'ERROR' ? 'critical' : 'warning', state: d === 'ERROR' ? 'Failing' : 'Unavailable' };

  const storage: Item = p.storageOk
    ? { name: 'Storage', tone: 'ok', state: 'Saving' }
    : { name: 'Storage', tone: 'critical', state: 'Not saving' };

  return [storage, network, latency, connections, capture, discovery];
}

export const MonitoringStatus: React.FC<MonitoringStatusProps> = props => {
  const items = [streamItem(props.connState), ...collectorItems(props)];
  const problems = items.filter(i => i.tone === 'critical' || i.tone === 'warning').length;

  return (
    <section className="noc-card mon-status" aria-labelledby="mon-status-title">
      <div className="mon-status__head">
        <h2 className="noc-card-title" id="mon-status-title">Monitoring status</h2>
        <span className="mon-status__summary">
          {props.isOffline ? 'Unknown while live data is missing' : problems === 0 ? 'Everything is collecting' : `${problems} need attention`}
        </span>
      </div>
      <ul className="mon-status__list">
        {items.map(item => {
          const Icon = ICON[item.tone];
          return (
            <li key={item.name} className={`mon-status__item tone-${item.tone}`}>
              <Icon size={14} aria-hidden="true" className="mon-status__icon" />
              <span className="mon-status__name">{item.name}</span>
              <span className="mon-status__state">{item.state}</span>
            </li>
          );
        })}
      </ul>
    </section>
  );
};
