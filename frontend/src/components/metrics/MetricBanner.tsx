import React from 'react';
import {
  TrendingDown,
  TrendingUp,
  Cpu,
  Layers,
  HardDrive,
  Clock,
  Activity
} from 'lucide-react';
import type {
  SystemTelemetry,
  NetworkThroughput,
  LatencySnapshot,
  ChartDataPoint,
  MetricHistory,
} from '../../types/telemetry';
import { formatBytes, formatUptime } from '../../utils/formatters';
import { LiveValue, Skeleton, Sparkline } from './Sparkline';

interface MetricBannerProps {
  system: SystemTelemetry | null;
  network: NetworkThroughput | null;
  latency: LatencySnapshot | null;
  isOffline: boolean;
  liveChartPoints?: ChartDataPoint[];
  metricHistory?: MetricHistory;
}

const isNum = (v: number | null | undefined): v is number => typeof v === 'number' && Number.isFinite(v);

export const MetricBanner: React.FC<MetricBannerProps> = ({
  system,
  network,
  latency,
  isOffline,
  liveChartPoints = [],
  metricHistory,
}) => {
  /**
   * Shows a value once it exists. Before the first sample: a loading
   * placeholder while connecting, a dash once we know we are offline.
   * After that, the last known value stays visible (dimmed when offline).
   */
  const show = (ready: boolean, render: () => React.ReactNode, width = '5ch') => {
    if (ready) return render();
    if (isOffline) return '—';
    return <Skeleton width={width} />;
  };

  const networkUnit = isOffline
    ? (network ? 'last known' : '')
    : network?.status === 'WARMING_UP' ? 'warming up' : network?.status === 'RESET' ? 'reset' : network?.status === 'STALE' ? 'no reading' : 'Mbps';

  const latencyValue = isNum(latency?.latency_last_ms) ? latency.latency_last_ms : latency?.latency_avg_ms;
  const latencyUnit = isOffline
    ? (isNum(latencyValue) ? 'last known' : '')
    : latency?.is_stale ? 'stale'
    : latency?.status === 'WARMING_UP' ? 'warming up'
    : latency?.status === 'UNREACHABLE' ? 'unreachable'
    : latency?.status === 'PARTIAL' ? 'partial'
    : latency?.status === 'ERROR' ? 'error'
    : 'ms';

  const cpu = system?.cpu.usage_percent;
  const ram = system?.memory.usage_percent;
  const disk = system?.disk.usage_percent;
  const stale = isOffline ? ' is-stale' : '';

  return (
    <section className={`noc-metric-banner${stale}`} aria-label="Live host and network metrics">
      <div className="noc-banner-cell highlight-dl">
        <div className="noc-cell-header">
          <div className="noc-cell-title">
            <TrendingDown size={14} className="color-dl" aria-hidden="true" />
            <span>Download</span>
          </div>
          <span className="noc-cell-delta mono">
            {network?.sample_interval_seconds ? `Δt: ${network.sample_interval_seconds}s` : ''}
          </span>
        </div>
        <div className="noc-cell-body">
          <LiveValue value={network?.download_mbps} minDelta={1} className="noc-cell-value mono color-dl">
            {show(isNum(network?.download_mbps), () => network!.download_mbps!.toFixed(3), '6ch')}
          </LiveValue>
          <span className="noc-cell-unit">{networkUnit}</span>
        </div>
        <Sparkline values={liveChartPoints.map(p => p.download)} color="var(--color-dl)" min={0} />
        <div className="noc-cell-sub mono">
          {network ? `${formatBytes(network.bytes_recv_total)} received` : show(false, () => null, '9ch')}
        </div>
      </div>

      <div className="noc-banner-cell highlight-ul">
        <div className="noc-cell-header">
          <div className="noc-cell-title">
            <TrendingUp size={14} className="color-ul" aria-hidden="true" />
            <span>Upload</span>
          </div>
          <span className="noc-cell-delta mono">
            {network?.sample_interval_seconds ? `Δt: ${network.sample_interval_seconds}s` : ''}
          </span>
        </div>
        <div className="noc-cell-body">
          <LiveValue value={network?.upload_mbps} minDelta={1} className="noc-cell-value mono color-ul">
            {show(isNum(network?.upload_mbps), () => network!.upload_mbps!.toFixed(3), '6ch')}
          </LiveValue>
          <span className="noc-cell-unit">{networkUnit}</span>
        </div>
        <Sparkline values={liveChartPoints.map(p => p.upload)} color="var(--color-ul)" min={0} />
        <div className="noc-cell-sub mono">
          {network ? `${formatBytes(network.bytes_sent_total)} sent` : show(false, () => null, '9ch')}
        </div>
      </div>

      <div className="noc-banner-cell">
        <div className="noc-cell-header">
          <div className="noc-cell-title">
            <Activity size={14} color="#f43f5e" aria-hidden="true" />
            <span>Latency</span>
          </div>
          <span className="noc-cell-sub-info mono">{latency?.target ?? ''}</span>
        </div>
        <div className="noc-cell-body">
          <LiveValue value={latencyValue} minDelta={20} threshold={0.5} className="noc-cell-value mono">
            {show(isNum(latencyValue), () => latencyValue!.toFixed(0), '3ch')}
          </LiveValue>
          <span className="noc-cell-unit">{latencyUnit}</span>
        </div>
        <Sparkline values={metricHistory?.latency ?? []} color="#f43f5e" min={0} />
        <div className="noc-cell-sub mono">
          {isNum(latency?.packet_loss_percent) ? `Loss: ${latency.packet_loss_percent.toFixed(1)}%` : 'Loss: —'}
          {isNum(latency?.probe_age_seconds) && !isOffline && (
            <span style={{ marginLeft: '6px', opacity: 0.75 }}>
              ({latency.probe_age_seconds.toFixed(0)}s ago)
            </span>
          )}
        </div>
      </div>

      <div className="noc-banner-cell">
        <div className="noc-cell-header">
          <div className="noc-cell-title">
            <Cpu size={14} color="#a78bfa" aria-hidden="true" />
            <span>CPU utilization</span>
          </div>
          <span className="noc-cell-sub-info">
            {system?.cpu.core_count_logical ? `${system.cpu.core_count_logical} cores` : ''}
          </span>
        </div>
        <div className="noc-cell-body">
          <LiveValue value={cpu} minDelta={20} threshold={0} className="noc-cell-value mono">
            {show(isNum(cpu), () => `${cpu}%`, '4ch')}
          </LiveValue>
          <span className="noc-cell-unit">
            {isOffline ? (isNum(cpu) ? 'last known' : '') : system?.cpu.is_ready === false ? 'priming' : 'load'}
          </span>
        </div>
        <Sparkline values={metricHistory?.cpu ?? []} color="#a78bfa" min={0} max={100} />
      </div>

      <div className="noc-banner-cell">
        <div className="noc-cell-header">
          <div className="noc-cell-title">
            <Layers size={14} color="#60a5fa" aria-hidden="true" />
            <span>System RAM</span>
          </div>
          <span className="noc-cell-sub-info mono">
            {system && isNum(ram) ? `${formatBytes(system.memory.used_bytes)} / ${formatBytes(system.memory.total_bytes)}` : ''}
          </span>
        </div>
        <div className="noc-cell-body">
          <span className="noc-cell-value mono">
            {show(!!system, () => (isNum(ram) ? `${ram}%` : '—'), '4ch')}
          </span>
          <span className="noc-cell-unit">{!system ? '' : isNum(ram) ? 'used' : 'no reading'}</span>
        </div>
        <div className="noc-mini-bar" role="presentation">
          <div
            className="noc-mini-bar-fill"
            style={{
              width: isNum(ram) ? `${Math.min(100, Math.max(3, ram))}%` : '0%',
              backgroundColor: '#60a5fa'
            }}
          />
        </div>
      </div>

      <div className="noc-banner-cell">
        <div className="noc-cell-header">
          <div className="noc-cell-title">
            <HardDrive size={14} color="#34d399" aria-hidden="true" />
            <span>Disk storage</span>
          </div>
          <span className="noc-cell-sub-info mono">{system?.disk.mount_point ?? ''}</span>
        </div>
        <div className="noc-cell-body">
          <span className="noc-cell-value mono">
            {show(!!system, () => (isNum(disk) ? `${disk}%` : '—'), '4ch')}
          </span>
          <span className="noc-cell-unit">{!system ? '' : isNum(disk) ? 'full' : 'no reading'}</span>
        </div>
        <div className="noc-mini-bar" role="presentation">
          <div
            className="noc-mini-bar-fill"
            style={{
              width: isNum(disk) ? `${Math.min(100, Math.max(3, disk))}%` : '0%',
              backgroundColor: '#34d399'
            }}
          />
        </div>
      </div>

      <div className="noc-banner-cell">
        <div className="noc-cell-header">
          <div className="noc-cell-title">
            <Clock size={14} color="#fbbf24" aria-hidden="true" />
            <span>Host uptime</span>
          </div>
        </div>
        <div className="noc-cell-body">
          <span className="noc-cell-value-compact mono">
            {show(!!system, () => formatUptime(system!.system_uptime_seconds), '8ch')}
          </span>
        </div>
        <div className="noc-cell-sub mono">
          {system
            ? `Booted ${new Date(system.boot_time_timestamp * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`
            : ''}
        </div>
      </div>
    </section>
  );
};
