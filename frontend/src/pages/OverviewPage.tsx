import React, { useState } from 'react';
import type { 
  SystemTelemetry, 
  NetworkThroughput, 
  ChartDataPoint,
  LatencySnapshot,
  HealthScoreData,
  MetricHistory
} from '../types/telemetry';
import { MetricBanner } from '../components/metrics/MetricBanner';
import { LayoutDashboard } from 'lucide-react';
import { PageHeader } from '../components/ui/PageHeader';
import { LazyThroughputChart } from '../components/charts/LazyThroughputChart';
import type { TimeRangeOption } from '../components/charts/ThroughputChart';
import { useThroughputHistory } from '../hooks/useThroughputHistory';
import { NetworkTotalsGrid } from '../components/metrics/NetworkTotalsGrid';
import { InterfacesTable } from '../components/tables/InterfacesTable';
import { NetworkQualitySection } from '../components/metrics/NetworkQualitySection';
import { NetworkHealthModule } from '../components/metrics/NetworkHealthModule';

interface OverviewPageProps {
  system: SystemTelemetry | null;
  network: NetworkThroughput | null;
  latency: LatencySnapshot | null;
  health: HealthScoreData | null;
  liveChartPoints: ChartDataPoint[];
  isOffline: boolean;
  metricHistory?: MetricHistory;
  onOpenAuth: () => void;
}

export const OverviewPage: React.FC<OverviewPageProps> = ({
  system,
  network,
  latency,
  health,
  liveChartPoints,
  isOffline,
  metricHistory,
  onOpenAuth
}) => {
  const [selectedRange, setSelectedRange] = useState<TimeRangeOption>('LIVE');
  const history = useThroughputHistory(selectedRange, isOffline);

  const activeChartData = selectedRange === 'LIVE' ? liveChartPoints : history.points;

  return (
    <div className="noc-page-container">
      <PageHeader
        icon={LayoutDashboard}
        title="Overview"
        subtitle="Live health of this host and its network, updated every 2 seconds."
      />
      <MetricBanner 
        system={system} 
        network={network} 
        latency={latency}
        isOffline={isOffline}
        liveChartPoints={liveChartPoints}
        metricHistory={metricHistory}
      />

      <NetworkHealthModule
        health={health}
        isOffline={isOffline}
      />

      <NetworkQualitySection
        latency={latency}
        isOffline={isOffline}
      />

      <LazyThroughputChart
        data={activeChartData}
        selectedRange={selectedRange}
        onRangeChange={setSelectedRange}
        isLoading={history.isLoading}
        error={history.error}
        onRetry={history.retry}
        onOpenAuth={onOpenAuth}
      />

      <div className="noc-grid-two">
        <NetworkTotalsGrid totals={system?.network_totals} />
        <InterfacesTable 
          interfaces={system?.interfaces || []} 
          throughputList={network?.interfaces || []}
        />
      </div>
    </div>
  );
};
