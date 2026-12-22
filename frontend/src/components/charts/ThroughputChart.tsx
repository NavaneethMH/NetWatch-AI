import React, { useState } from 'react';
import { 
  ResponsiveContainer, 
  AreaChart, 
  Area, 
  XAxis, 
  YAxis, 
  Tooltip 
} from 'recharts';
import { AlertCircle, KeyRound, RefreshCw } from 'lucide-react';
import type { ChartDataPoint } from '../../types/telemetry';
import type { LoadError } from '../../utils/loadError';
import { StateMessage } from '../ui/StateMessage';
import { formatRate } from '../../utils/formatters';

export type TimeRangeOption = 'LIVE' | '5m' | '15m' | '1h';

interface ThroughputChartProps {
  data: ChartDataPoint[];
  selectedRange: TimeRangeOption;
  onRangeChange: (range: TimeRangeOption) => void;
  isLoading?: boolean;
  /** Why stored history failed to load. Live data never sets this. */
  error?: LoadError | null;
  onRetry?: () => void;
  onOpenAuth?: () => void;
}

export const ThroughputChart: React.FC<ThroughputChartProps> = ({
  data,
  selectedRange,
  onRangeChange,
  isLoading = false,
  error = null,
  onRetry,
  onOpenAuth
}) => {
  const [hoveredPoint, setHoveredPoint] = useState<ChartDataPoint | null>(null);

  return (
    <div className="noc-panel noc-chart-panel">
      <div className="noc-panel-header">
        <div className="noc-panel-title-group">
          <h2 className="noc-panel-title">Network throughput</h2>
          <span className="noc-panel-subtitle">
            {selectedRange === 'LIVE' ? 'Live, from the telemetry stream' : `Stored history, last ${selectedRange}`}
          </span>
        </div>

        <div className="noc-panel-actions">
          <div className="noc-chart-legend">
            <div className="noc-legend-item">
              <span className="noc-legend-dot bg-dl"></span>
              <span>Download</span>
            </div>
            <div className="noc-legend-item">
              <span className="noc-legend-dot bg-ul"></span>
              <span>Upload</span>
            </div>
          </div>

          <div className="noc-pill-group" role="group" aria-label="Time range">
            {(['LIVE', '5m', '15m', '1h'] as TimeRangeOption[]).map(option => (
              <button
                key={option}
                type="button"
                onClick={() => onRangeChange(option)}
                aria-pressed={selectedRange === option}
                className={`noc-pill-btn ${selectedRange === option ? 'active' : ''}`}
              >
                {option === 'LIVE' ? 'Live' : option}
              </button>
            ))}
          </div>
        </div>
      </div>

      {error && data.length > 0 && (
        <div className="noc-notice tone-critical" role="alert">
          <AlertCircle size={14} aria-hidden="true" />
          <span>{error.title}. Showing the last data that loaded.</span>
        </div>
      )}

      <div className="noc-chart-canvas">
        {isLoading ? (
          <div className="noc-empty-state">
            <RefreshCw size={20} className="animate-spin text-dim" />
            <span>Loading telemetry…</span>
          </div>
        ) : error && data.length === 0 ? (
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
                <button type="button" className="noc-btn-secondary" onClick={onRetry}>
                  <RefreshCw size={14} aria-hidden="true" /> Try again
                </button>
              )
            }
          />
        ) : data.length === 0 && selectedRange !== 'LIVE' ? (
          <StateMessage
            title={`No samples stored in the last ${selectedRange}`}
            body="NetWatch stores a sample every 2 seconds while the backend runs. Older data is on the History page."
            actions={
              <button type="button" className="noc-btn-secondary" onClick={() => onRangeChange('LIVE')}>
                Show live throughput
              </button>
            }
          />
        ) : data.length === 0 ? (
          <div className="noc-empty-state">
            <span className="noc-empty-title">Waiting for the first live sample</span>
            <span className="noc-empty-desc">The chart starts once two samples have arrived.</span>
          </div>
        ) : (
          <ResponsiveContainer width="100%" height={260}>
            <AreaChart 
              data={data} 
              margin={{ top: 12, right: 12, left: 0, bottom: 0 }}
              onMouseMove={(e: any) => {
                if (e && e.activePayload && e.activePayload.length) {
                  setHoveredPoint(e.activePayload[0].payload);
                }
              }}
              onMouseLeave={() => setHoveredPoint(null)}
            >
              <defs>
                <linearGradient id="nocDlGrad" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor="#10b981" stopOpacity={0.35} />
                  <stop offset="95%" stopColor="#10b981" stopOpacity={0.0} />
                </linearGradient>
                <linearGradient id="nocUlGrad" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor="#00d4ff" stopOpacity={0.35} />
                  <stop offset="95%" stopColor="#00d4ff" stopOpacity={0.0} />
                </linearGradient>
              </defs>
              <XAxis
                dataKey="time"
                stroke="var(--text-dim)"
                fontSize={12}
                tickLine={false}
                axisLine={{ stroke: 'var(--border-subtle)' }}
                dy={6}
              />
              <YAxis
                stroke="var(--text-dim)"
                fontSize={12}
                tickLine={false}
                axisLine={{ stroke: 'var(--border-subtle)' }}
                tickFormatter={(v) => `${v} Mbps`}
                width={72}
                domain={[0, 'auto']}
              />
              <Tooltip
                contentStyle={{
                  backgroundColor: 'var(--bg-secondary)',
                  border: '1px solid var(--border-subtle)',
                  borderRadius: '4px',
                  fontSize: '12px',
                  boxShadow: '0 4px 12px rgba(0,0,0,0.5)'
                }}
                itemStyle={{ color: 'var(--text-main)' }}
                formatter={(val: any) => [val !== null ? formatRate(Number(val)) : 'No data']}
              />
              <Area
                type="linear"
                dataKey="download"
                stroke="#10b981"
                strokeWidth={1.8}
                fillOpacity={1}
                fill="url(#nocDlGrad)"
                name="Download"
                isAnimationActive={false}
                connectNulls={false}
              />
              <Area
                type="linear"
                dataKey="upload"
                stroke="#00d4ff"
                strokeWidth={1.8}
                fillOpacity={1}
                fill="url(#nocUlGrad)"
                name="Upload"
                isAnimationActive={false}
                connectNulls={false}
              />
            </AreaChart>
          </ResponsiveContainer>
        )}
      </div>

      {hoveredPoint && (
        <div className="noc-chart-readout">
          <span className="mono text-dim">{hoveredPoint.time}</span>
          <span className="noc-readout-sep">|</span>
          <span className="mono color-dl">↓ {hoveredPoint.download !== null ? formatRate(hoveredPoint.download) : 'No data'}</span>
          <span className="noc-readout-sep">|</span>
          <span className="mono color-ul">↑ {hoveredPoint.upload !== null ? formatRate(hoveredPoint.upload) : 'No data'}</span>
          <span className="noc-readout-sep">|</span>
          <span className="mono text-muted">{hoveredPoint.status}</span>
        </div>
      )}
    </div>
  );
};
