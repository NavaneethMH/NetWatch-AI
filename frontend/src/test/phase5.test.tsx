import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { AlertsPage } from '../pages/AlertsPage';
import { MonitoringStatus } from '../components/overview/MonitoringStatus';
import { SecurityStatus } from '../components/overview/SecurityStatus';
import { NetworkHealthModule } from '../components/metrics/NetworkHealthModule';
import { InterfacesTable } from '../components/tables/InterfacesTable';
import type { AlertItemData, AlertSummaryData, InterfaceInfo, NetworkThroughput } from '../types/telemetry';
import { json, mockApi, requestsTo } from './helpers';

const noop = () => {};

const alert = (overrides: Partial<AlertItemData> = {}): AlertItemData => ({
  id: 1, alert_id: 'a-1', type: 'PORT_SCAN_INBOUND', title: 'Possible inbound port scan', category: 'threat',
  explanation: '', common_causes: [], evidence: [], severity: 'CRITICAL', status: 'OPEN',
  source: '192.0.2.44', message: 'Many ports', metric_name: 'ports', observed_value: 212, threshold_value: 40,
  opened_at: 1_800_000_000, opened_at_utc: '', acknowledged_at: null, acknowledged_at_utc: null,
  resolved_at: null, resolved_at_utc: null, last_seen_at: 1_800_000_000, last_seen_at_utc: '',
  occurrence_count: 1, ...overrides,
});

const summary: AlertSummaryData = {
  total_active: 2, open_count: 1, acknowledged_count: 1, critical_count: 1, warning_count: 0, medium_count: 1, info_count: 0,
};

const statusGroup = () => within(screen.getByRole('group', { name: 'Status' }));

describe('AlertsPage, Active by default', () => {
  it('loads new and acknowledged alerts, most severe first, with counts on the filters', async () => {
    const api = mockApi({
      '/api/alerts?limit=150&status=OPEN': json({ items: [alert({ id: 2, title: 'Unusual DNS traffic', severity: 'MEDIUM' })] }),
      '/api/alerts?limit=150&status=ACKNOWLEDGED': json({ items: [alert({ status: 'ACKNOWLEDGED' })] }),
      '/api/alerts/trend': json({ items: [] }),
    });
    render(<AlertsPage alertsSummary={summary} onOpenAuth={noop} />);
    const rows = await screen.findAllByRole('row');
    expect(rows[1].textContent).toContain('Possible inbound port scan'); // critical before medium
    expect(rows[2].textContent).toContain('Unusual DNS traffic');
    expect(requestsTo(api, '/api/alerts?limit=150&status=OPEN')).toHaveLength(1);
    expect(requestsTo(api, '/api/alerts?limit=150&status=ACKNOWLEDGED')).toHaveLength(1);
    expect(statusGroup().getByRole('button', { name: 'Active 2' }).getAttribute('aria-pressed')).toBe('true');
    expect(statusGroup().getByRole('button', { name: 'Resolved' })).toBeTruthy();
    expect(statusGroup().getByRole('button', { name: 'All' })).toBeTruthy();
  });

  it('shows resolved alerts only when asked', async () => {
    const api = mockApi({
      '/api/alerts?limit=150&status=RESOLVED': json({ items: [alert({ status: 'RESOLVED', title: 'Old sweep' })] }),
      '/api/alerts?limit=150&status=': json({ items: [] }),
      '/api/alerts/trend': json({ items: [] }),
    });
    render(<AlertsPage alertsSummary={summary} onOpenAuth={noop} />);
    await screen.findByText('No active alerts');
    expect(screen.queryByText('Old sweep')).toBeNull();
    fireEvent.click(statusGroup().getByRole('button', { name: 'Resolved' }));
    expect(await screen.findByText('Old sweep')).toBeTruthy();
    expect(requestsTo(api, '/api/alerts?limit=150&status=RESOLVED')).toHaveLength(1);
  });

  it('searches the loaded alerts and says when the 150-alert limit is reached', async () => {
    const many = Array.from({ length: 149 }, (_, i) => alert({ id: i + 10, source: `198.51.100.${i}`, severity: 'INFO' }));
    mockApi({
      '/api/alerts?limit=150&status=OPEN': json({ items: [alert({ id: 1, source: '192.0.2.44' }), ...many] }),
      '/api/alerts?limit=150&status=ACKNOWLEDGED': json({ items: [] }),
      '/api/alerts/trend': json({ items: [] }),
    });
    render(<AlertsPage alertsSummary={summary} onOpenAuth={noop} />);
    expect(await screen.findByText(/Only the 150 most recent alerts are shown/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Search'), { target: { value: '192.0.2.44' } });
    await waitFor(() => expect(screen.getByText(/1 of 150 loaded alerts match "192.0.2.44"/)).toBeTruthy());
  });
});

describe('Overview status panels', () => {
  const props = {
    connState: 'LIVE' as const, isOffline: false, storageOk: true,
    network: { status: 'STALE' } as NetworkThroughput, latency: null,
    connections: { status: 'LIVE', total: 1, tcp: 1, udp: 0, established: 1 } as never,
    protocols: { status: 'PERMISSION_REQUIRED' } as never,
    devices: { online: 1, known: 2, discovery_status: 'IDLE', last_scan_utc: null },
  };

  it('names each collector that is not working', () => {
    render(<MonitoringStatus {...props} />);
    expect(screen.getByText('2 need attention')).toBeTruthy();
    const counters = screen.getByText('Network counters').closest('li')!;
    expect(within(counters).getByText('Not reading')).toBeTruthy();
    expect(screen.getByText('Needs administrator rights')).toBeTruthy();
  });

  it('marks every collector unknown while live data is missing', () => {
    render(<MonitoringStatus {...props} isOffline connState="OFFLINE" />);
    expect(screen.getAllByText('Unknown')).toHaveLength(6);
  });

  it('keeps a possible threat apart from a perfect health score', async () => {
    mockApi({
      '/api/alerts?status=OPEN': json({ items: [alert()] }),
      '/api/alerts?status=ACKNOWLEDGED': json({ items: [] }),
    });
    render(
      <>
        <SecurityStatus summary={{ ...summary, total_active: 1, acknowledged_count: 0, medium_count: 0 }} isOffline={false} />
        <NetworkHealthModule health={{ score: 100, status: 'HEALTHY', timestamp: 0, timestamp_utc: '', deductions: [] }} />
      </>,
    );
    expect(screen.getByText('100')).toBeTruthy();
    expect(screen.getByText('Healthy')).toBeTruthy();
    expect(await screen.findByText('Possible inbound port scan')).toBeTruthy();
    expect(screen.getByText(/not confirmed attacks/)).toBeTruthy();
  });
});

describe('InterfacesTable', () => {
  const iface = (name: string, up: boolean, speed: number): InterfaceInfo =>
    ({ name, is_up: up, speed_mbps: speed, mtu: 1500, addresses: [] }) as unknown as InterfaceInfo;

  it('shows no stray zero for an adapter without a link speed, and no rate for a down adapter', () => {
    const { container } = render(<InterfacesTable hasData interfaces={[iface('Ethernet', false, 0)]} />);
    const cells = [...container.querySelectorAll('td')].map(td => td.textContent);
    expect(cells).not.toContain('0');
    expect(cells.filter(c => c === '—').length).toBeGreaterThanOrEqual(4);
  });

  it('does not blame permissions before the first sample', () => {
    render(<InterfacesTable hasData={false} interfaces={[]} />);
    expect(screen.getByText('No adapter data yet')).toBeTruthy();
    expect(screen.queryByText(/permissions/)).toBeNull();
  });
});
