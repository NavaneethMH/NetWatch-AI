import React, { useState } from 'react';
import type {
  AlertSummaryData,
  ChartDataPoint,
  ConnectionState,
  ConnectionSummary,
  DeviceSummary,
  HealthScoreData,
  LatencySnapshot,
  MetricHistory,
  NetworkThroughput,
  ProtocolSummary,
  SystemTelemetry,
} from '../types/telemetry';
import { LayoutDashboard } from 'lucide-react';
import { PageHeader } from '../components/ui/PageHeader';
import { MetricBanner } from '../components/metrics/MetricBanner';
import { LazyThroughputChart } from '../components/charts/LazyThroughputChart';
import type { TimeRangeOption } from '../components/charts/ThroughputChart';
import { useThroughputHistory } from '../hooks/useThroughputHistory';
import { NetworkQualitySection } from '../components/metrics/NetworkQualitySection';
import { NetworkHealthModule } from '../components/metrics/NetworkHealthModule';
import { MonitoringStatus } from '../components/overview/MonitoringStatus';
import { SecurityStatus } from '../components/overview/SecurityStatus';
import { NetworkGlance } from '../components/overview/NetworkGlance';

interface OverviewPageProps {
  system: SystemTelemetry | null;
  network: NetworkThroughput | null;
  latency: LatencySnapshot | null;
  health: HealthScoreData | null;
  alerts: AlertSummaryData | null;
  devices: DeviceSummary | null;
  connections: ConnectionSummary | null;
  protocols: ProtocolSummary | null;
  connState: ConnectionState;
  storageOk: boolean;
  activeInterface: string | null;
  liveChartPoints: ChartDataPoint[];
  isOffline: boolean;
  metricHistory?: MetricHistory;
  onOpenAuth: () => void;
}

/**
 * The operator's first questions, in order: is monitoring working, is anything
 * suspicious, how is the host and its network, and what is the traffic doing.
 */
export const OverviewPage: React.FC<OverviewPageProps> = props => {
  const { system, network, latency, isOffline } = props;
  const [selectedRange, setSelectedRange] = useState<TimeRangeOption>('LIVE');
  const history = useThroughputHistory(selectedRange, isOffline);
  const chartData = selectedRange === 'LIVE' ? props.liveChartPoints : history.points;

  return (
    <div className="noc-page-container">
      <PageHeader
        icon={LayoutDashboard}
        title="Overview"
        subtitle="Live state of this host and its network, updated every 2 seconds."
      />

      <MonitoringStatus
        connState={props.connState}
        isOffline={isOffline}
        storageOk={props.storageOk}
        network={network}
        latency={latency}
        connections={props.connections}
        protocols={props.protocols}
        devices={props.devices}
      />

      <div className="overview-pair">
        <SecurityStatus summary={props.alerts} isOffline={isOffline} />
        <NetworkHealthModule health={props.health} isOffline={isOffline} />
      </div>

      <MetricBanner
        system={system}
        network={network}
        latency={latency}
        isOffline={isOffline}
        liveChartPoints={props.liveChartPoints}
        metricHistory={props.metricHistory}
      />

      <LazyThroughputChart
        data={chartData}
        selectedRange={selectedRange}
        onRangeChange={setSelectedRange}
        isLoading={history.isLoading}
        error={history.error}
        onRetry={history.retry}
        onOpenAuth={props.onOpenAuth}
      />

      <div className="overview-pair">
        <NetworkGlance
          activeInterface={props.activeInterface}
          adapterCount={system ? system.interfaces.length : null}
          totals={system?.network_totals}
          devices={props.devices}
          connections={props.connections}
          protocols={props.protocols}
          isOffline={isOffline}
        />
        <NetworkQualitySection latency={latency} isOffline={isOffline} />
      </div>
    </div>
  );
};
