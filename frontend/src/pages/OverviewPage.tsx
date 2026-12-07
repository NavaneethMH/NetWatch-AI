import React, { useState, useEffect } from 'react';
import { apiUrl } from '../utils/api';
import { getAuthHeaders } from '../utils/auth';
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
import { ThroughputChart } from '../components/charts/ThroughputChart';
import type { TimeRangeOption } from '../components/charts/ThroughputChart';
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
}

export const OverviewPage: React.FC<OverviewPageProps> = ({
  system,
  network,
  latency,
  health,
  liveChartPoints,
  isOffline,
  metricHistory
}) => {
  const [selectedRange, setSelectedRange] = useState<TimeRangeOption>('LIVE');
  const [historicalPoints, setHistoricalPoints] = useState<ChartDataPoint[]>([]);
  const [isLoadingHistory, setIsLoadingHistory] = useState<boolean>(false);

  useEffect(() => {
    if (selectedRange === 'LIVE') {
      setHistoricalPoints([]);
      return;
    }

    let limit = 60;
    if (selectedRange === '5m') limit = 150;
    else if (selectedRange === '15m') limit = 450;
    else if (selectedRange === '1h') limit = 1000;

    setIsLoadingHistory(true);
    fetch(apiUrl(`/api/network/history?limit=${limit}&order=asc`), {
      headers: getAuthHeaders(),
      credentials: 'include',
    })
      .then(res => res.json())
      .then(data => {
        const points: ChartDataPoint[] = (data.items || []).map((item: any) => {
          const d = new Date(item.timestamp * 1000);
          return {
            time: d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }),
            timestamp: item.timestamp,
            download: item.download_mbps,
            upload: item.upload_mbps,
            status: item.status
          };
        });
        setHistoricalPoints(points);
      })
      .catch(err => {
        console.error('Failed to load historical range:', err);
      })
      .finally(() => {
        setIsLoadingHistory(false);
      });
  }, [selectedRange]);

  const activeChartData = selectedRange === 'LIVE' ? liveChartPoints : historicalPoints;

  return (
    <div className="noc-page-container">
      <PageHeader
        icon={LayoutDashboard}
        title="Overview"
        subtitle="Live health of this host and its network, updated every second."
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

      <ThroughputChart
        data={activeChartData}
        selectedRange={selectedRange}
        onRangeChange={setSelectedRange}
        isLoading={isLoadingHistory}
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
