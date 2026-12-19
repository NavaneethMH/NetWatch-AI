import { lazy, Suspense } from 'react';
import type { ComponentProps } from 'react';
import type { ThroughputChart } from './ThroughputChart';
import { ErrorBoundary } from '../ui/ErrorBoundary';

const Chart = lazy(() => import('./ThroughputChart').then(m => ({ default: m.ThroughputChart })));

/**
 * The charting library is by far the largest part of the app. Loading it after the
 * page lets status, alerts and health show first. If it fails, only the chart is lost.
 */
export const LazyThroughputChart: React.FC<ComponentProps<typeof ThroughputChart>> = props => (
  <ErrorBoundary subject="The throughput chart">
    <Suspense
      fallback={
        <div className="noc-card" style={{ minHeight: '360px' }} aria-busy="true">
          <span className="sr-only">Loading chart…</span>
        </div>
      }
    >
      <Chart {...props} />
    </Suspense>
  </ErrorBoundary>
);
