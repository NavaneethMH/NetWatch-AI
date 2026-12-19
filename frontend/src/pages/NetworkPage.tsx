import React, { useState } from 'react';
import type { ChartDataPoint, NetworkTotals, LatencySnapshot } from '../types/telemetry';
import { LazyThroughputChart } from '../components/charts/LazyThroughputChart';
import type { TimeRangeOption } from '../components/charts/ThroughputChart';
import { useThroughputHistory } from '../hooks/useThroughputHistory';
import { NetworkTotalsGrid } from '../components/metrics/NetworkTotalsGrid';
import { NetworkQualitySection } from '../components/metrics/NetworkQualitySection';
import { Network } from 'lucide-react';
import { PageHeader } from '../components/ui/PageHeader';

interface NetworkPageProps {
  liveChartPoints: ChartDataPoint[];
  totals?: NetworkTotals;
  latency?: LatencySnapshot | null;
  isOffline?: boolean;
  onOpenAuth: () => void;
}

export const NetworkPage: React.FC<NetworkPageProps> = ({ 
  liveChartPoints, 
  totals,
  latency = null,
  isOffline = false,
  onOpenAuth
}) => {
  const [selectedRange, setSelectedRange] = useState<TimeRangeOption>('LIVE');
  const history = useThroughputHistory(selectedRange, isOffline);

  const activeChartData = selectedRange === 'LIVE' ? liveChartPoints : history.points;

  return (
    <div className="noc-page-container">
      <PageHeader
        icon={Network}
        title="Network"
        subtitle="Latency, packet loss and throughput for the active connection."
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

      <div style={{ marginTop: '20px' }}>
        <NetworkTotalsGrid totals={totals} />
      </div>
    </div>
  );
};
