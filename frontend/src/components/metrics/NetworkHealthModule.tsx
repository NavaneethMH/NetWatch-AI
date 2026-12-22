import React from 'react';
import { Activity, AlertOctagon, AlertTriangle, Clock, HelpCircle, ShieldCheck, XCircle } from 'lucide-react';
import type { HealthScoreData } from '../../types/telemetry';

interface NetworkHealthModuleProps {
  health: HealthScoreData | null;
  isOffline?: boolean;
}

const STATUS: Record<string, { tone: string; label: string; Icon: React.ElementType }> = {
  HEALTHY: { tone: 'tone-ok', label: 'Healthy', Icon: ShieldCheck },
  DEGRADED: { tone: 'tone-warning', label: 'Degraded', Icon: AlertTriangle },
  POOR: { tone: 'tone-high', label: 'Poor', Icon: AlertTriangle },
  CRITICAL: { tone: 'tone-critical', label: 'Critical', Icon: AlertOctagon },
};

/**
 * Host and network health only. Possible threats are reported by alerts,
 * which the Overview shows beside this score rather than inside it.
 */
export const NetworkHealthModule: React.FC<NetworkHealthModuleProps> = ({ health, isOffline = false }) => {
  const known = !isOffline && health !== null;
  const status = known ? STATUS[health.status] ?? { tone: '', label: health.status, Icon: HelpCircle } : null;
  const deductions = known ? health.deductions ?? [] : [];

  return (
    <section className="noc-card noc-health-module" aria-labelledby="health-title">
      <div className="noc-health-header">
        <h2 className="noc-card-title" id="health-title">
          <Activity size={14} aria-hidden="true" />
          <span>Host and network health</span>
        </h2>
        {status ? (
          <span className={`noc-status-badge ${status.tone}`}>
            <status.Icon size={12} aria-hidden="true" /> {status.label}
          </span>
        ) : (
          <span className={`noc-status-badge ${isOffline ? 'tone-critical' : 'tone-info'}`}>
            {isOffline ? <XCircle size={12} aria-hidden="true" /> : <Clock size={12} aria-hidden="true" />}
            {isOffline ? 'No live data' : 'Warming up'}
          </span>
        )}
      </div>

      <div className="noc-health-body">
        <div className="noc-health-primary">
          <div className="noc-health-score-row">
            <span className="noc-health-num mono">{known ? health.score : '—'}</span>
            <span className="noc-health-denom mono">/ 100</span>
          </div>
          <div className="noc-health-bar-container" aria-hidden="true">
            {known && (
              <div
                className={`noc-health-bar-fill ${health.status.toLowerCase()}`}
                style={{ width: `${Math.min(100, Math.max(0, health.score))}%` }}
              />
            )}
          </div>
        </div>

        <div className="noc-health-deductions">
          {!known ? (
            <p className="noc-health-subtext">
              {isOffline ? 'The score needs live data.' : 'Waiting for the first health check.'}
            </p>
          ) : deductions.length === 0 ? (
            <p className="noc-health-subtext">
              CPU, memory, disk, latency, packet loss and network counters are within their limits.
            </p>
          ) : (
            <ul className="noc-deductions-chips" aria-label="What lowers the score">
              {deductions.map((d, idx) => (
                <li key={idx} className="noc-deduction-chip">
                  <span className="noc-deduction-points mono">−{d.points}</span>
                  <span className="noc-deduction-text">{d.reason}</span>
                  {d.observed_value && <span className="noc-deduction-val mono">{d.observed_value}</span>}
                </li>
              ))}
            </ul>
          )}
          <p className="noc-health-scope">Possible threats are shown under Security status, not in this score.</p>
        </div>
      </div>
    </section>
  );
};
