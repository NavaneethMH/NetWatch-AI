import React from 'react';
import type { LatencySnapshot } from '../../types/telemetry';
import { Activity, AlertTriangle, CheckCircle2, Clock, XCircle } from 'lucide-react';
import { formatWhen } from '../../utils/formatters';

interface NetworkQualitySectionProps {
  latency: LatencySnapshot | null;
  isOffline: boolean;
}

type Tone = 'ok' | 'warning' | 'critical' | 'info';

/** The probe's state as one labelled badge. Values below stay neutral. */
function probeState(latency: LatencySnapshot | null, isOffline: boolean): { tone: Tone; label: string; Icon: React.ElementType } {
  if (isOffline) return { tone: 'critical', label: 'No live data', Icon: XCircle };
  if (!latency) return { tone: 'info', label: 'Waiting for the first probe', Icon: Clock };
  if (latency.is_stale) return { tone: 'warning', label: 'Probe results out of date', Icon: AlertTriangle };
  switch (latency.status) {
    case 'LIVE': return { tone: 'ok', label: 'Reachable', Icon: CheckCircle2 };
    case 'PARTIAL': return { tone: 'warning', label: 'Some probes lost', Icon: AlertTriangle };
    case 'UNREACHABLE': return { tone: 'critical', label: 'Unreachable', Icon: XCircle };
    case 'ERROR': return { tone: 'critical', label: 'Probe failed', Icon: AlertTriangle };
    default: return { tone: 'info', label: 'Warming up', Icon: Clock };
  }
}

const ms = (v: number | null | undefined, digits = 1) => (typeof v === 'number' && Number.isFinite(v) ? `${v.toFixed(digits)} ms` : '—');

export const NetworkQualitySection: React.FC<NetworkQualitySectionProps> = ({ latency, isOffline }) => {
  const { tone, label, Icon } = probeState(latency, isOffline);
  const show = !isOffline && latency !== null;
  const loss = latency?.packet_loss_percent;

  return (
    <section className={`noc-card${isOffline ? ' is-stale' : ''}`} aria-labelledby="quality-title">
      <div className="noc-card-header">
        <h2 className="noc-card-title" id="quality-title">
          <Activity size={16} aria-hidden="true" />
          <span>Connection quality</span>
        </h2>
        <span className={`noc-status-badge tone-${tone}`}>
          <Icon size={12} aria-hidden="true" /> {label}
        </span>
      </div>

      <dl className="noc-quality-grid">
        <div>
          <dt>Probe target</dt>
          <dd className="mono">{latency?.target || '—'}</dd>
        </div>
        <div>
          <dt>Average latency</dt>
          <dd className="mono">{show ? ms(latency.latency_avg_ms) : '—'}</dd>
        </div>
        <div>
          <dt>Min / max latency</dt>
          <dd className="mono">
            {show && latency.latency_min_ms != null && latency.latency_max_ms != null
              ? `${ms(latency.latency_min_ms, 0)} / ${ms(latency.latency_max_ms, 0)}`
              : '—'}
          </dd>
        </div>
        <div>
          <dt>Packet loss</dt>
          <dd className="mono">{show && typeof loss === 'number' ? `${loss.toFixed(1)}%` : '—'}</dd>
        </div>
        <div>
          <dt>Last probe</dt>
          <dd className="mono">
            {latency?.timestamp ? formatWhen(latency.timestamp, true) : '—'}
            {show && latency.probe_age_seconds != null && (
              <span className="noc-quality-age"> ({latency.probe_age_seconds.toFixed(0)} s ago)</span>
            )}
          </dd>
        </div>
      </dl>
    </section>
  );
};
