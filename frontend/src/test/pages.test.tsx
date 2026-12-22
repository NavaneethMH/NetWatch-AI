import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ConnectionBanner } from '../components/layout/ConnectionBanner';
import { MetricBanner } from '../components/metrics/MetricBanner';
import { ErrorBoundary } from '../components/ui/ErrorBoundary';
import { AlertsPage } from '../pages/AlertsPage';
import { ConnectionsPage } from '../pages/ConnectionsPage';
import { DevicesPage } from '../pages/DevicesPage';
import { HistoryPage } from '../pages/HistoryPage';
import { ProtocolsPage } from '../pages/ProtocolsPage';
import type { AlertItemData, ConnectionSummary, ProtocolSummary, TimeSeriesPoint, TimeSeriesResponse } from '../types/telemetry';
import { loginWithKey } from '../utils/auth';
import { withGaps } from '../utils/withGaps';
import { json, mockApi, requestsTo, sample } from './helpers';

const noop = () => {};

const alert = (overrides: Partial<AlertItemData> = {}): AlertItemData => ({
  id: 7, alert_id: 'a-7', type: 'PORT_SCAN_OUT', title: 'Possible port scan', category: 'threat',
  explanation: 'Many ports were tried.', common_causes: [], evidence: [], severity: 'WARNING', status: 'OPEN',
  source: '192.0.2.5', message: 'Many ports on 192.0.2.5', metric_name: 'ports', observed_value: 20, threshold_value: 15,
  opened_at: 1_800_000_000, opened_at_utc: '2027-01-15T08:00:00Z', acknowledged_at: null, acknowledged_at_utc: null,
  resolved_at: null, resolved_at_utc: null, last_seen_at: 1_800_000_000, last_seen_at_utc: '2027-01-15T08:00:00Z',
  occurrence_count: 1, ...overrides,
});

describe('every data page', () => {
  type Page = (onOpenAuth: () => void) => React.ReactElement;
  const pages: [string, string, Page][] = [
    ['Alerts', '/api/alerts', open => <AlertsPage alertsSummary={null} onOpenAuth={open} />],
    ['Connections', '/api/connections', open => <ConnectionsPage onOpenAuth={open} />],
    ['Devices', '/api/devices', open => <DevicesPage onOpenAuth={open} />],
    ['Protocols', '/api/protocols', open => <ProtocolsPage onOpenAuth={open} />],
    ['History', '/api/analytics', open => <HistoryPage onOpenAuth={open} />],
  ];

  it.each(pages)('%s shows a failed load as an error with a way to retry', async (_, path, page) => {
    const routes: Record<string, Response> = { [path]: json({}, 500) };
    const api = mockApi(routes);
    render(page(noop));
    await screen.findAllByText(/^Couldn't load/);
    const before = requestsTo(api, path).length;
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(requestsTo(api, path).length).toBeGreaterThan(before));
  });

  it.each(pages)('%s offers sign-in when signed out', async (_, path, page) => {
    mockApi({ [path]: json({}, 401) });
    const onOpenAuth = vi.fn();
    render(page(onOpenAuth));
    fireEvent.click(await screen.findByRole('button', { name: /Sign in/ }));
    expect(onOpenAuth).toHaveBeenCalled();
  });

  it.each(pages)('%s loads its data once the operator has signed in', async (_, path, page) => {
    const routes: Record<string, Response> = { [path]: json({}, 401), '/api/auth/session': json({ auth_method: 'cookie' }) };
    const api = mockApi(routes);
    render(page(noop));
    await screen.findByRole('button', { name: /Sign in/ });
    const before = requestsTo(api, path).length;
    await act(async () => { await loginWithKey('synthetic'); });
    await waitFor(() => expect(requestsTo(api, path).length).toBeGreaterThan(before));
  });
});

describe('DevicesPage', () => {
  it('starts one scan, follows it closely and notices the end', async () => {
    vi.useFakeTimers();
    const advance = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
    const status = (value: string) => json({ status: value, discovery_method: 'arp' });
    let accept: (r: Response) => void = () => {};
    const routes: Record<string, Response | (() => Promise<Response>)> = {
      '/api/devices': json({ items: [], total: 0, count: 0 }),
      '/api/devices/discovery/status': status('IDLE'),
      '/api/devices/scan': () => new Promise<Response>(resolve => { accept = resolve; }),
    };
    const api = mockApi(routes);
    render(<DevicesPage onOpenAuth={noop} />);
    await advance(0);
    const scan = screen.getAllByRole('button', { name: /Scan network|Scan now/ })[0];
    fireEvent.click(scan);
    fireEvent.click(scan); // an impatient second click
    await advance(0);
    expect(requestsTo(api, '/api/devices/scan')).toHaveLength(1);
    routes['/api/devices/discovery/status'] = status('SCANNING');
    accept(json({ status: 'started' }));
    await advance(0);
    const polls = () => requestsTo(api, '/api/devices/discovery/status').length;
    const before = polls();
    await advance(6_100);
    expect(polls() - before).toBe(3);
    routes['/api/devices/discovery/status'] = status('IDLE');
    await advance(2_000);
    expect(screen.queryByText('Scanning…')).toBeNull();
    const after = polls();
    await advance(6_100);
    expect(polls() - after).toBe(0); // back to every 10 seconds
  });
});

describe('AlertsPage', () => {
  it('acknowledges an alert', async () => {
    const api = mockApi({
      '/api/alerts': json({ items: [alert()] }),
      '/api/alerts/7/acknowledge': json({ alert: alert({ status: 'ACKNOWLEDGED' }) }),
      '/api/alerts/trend': json({ items: [] }),
    });
    render(<AlertsPage alertsSummary={null} onOpenAuth={noop} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Acknowledge' }));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Acknowledge' })).toBeNull());
    const [[, init]] = requestsTo(api, '/api/alerts/7/acknowledge');
    expect(init).toMatchObject({ method: 'POST', credentials: 'include' });
  });

  it('says so when acknowledging fails, and leaves the alert open', async () => {
    mockApi({
      '/api/alerts': json({ items: [alert()] }),
      '/api/alerts/7/acknowledge': json({}, 500),
      '/api/alerts/trend': json({ items: [] }),
    });
    render(<AlertsPage alertsSummary={null} onOpenAuth={noop} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Acknowledge' }));
    expect(await screen.findByText(/"Possible port scan" wasn't acknowledged/)).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Acknowledge' })).toBeTruthy();
  });

  it('does not claim "no alerts" while another filter is still loading', async () => {
    const routes: Record<string, Response | (() => Promise<Response>)> = {
      '/api/alerts': json({ items: [] }), '/api/alerts/trend': json({ items: [] }),
    };
    mockApi(routes);
    render(<AlertsPage alertsSummary={null} onOpenAuth={noop} />);
    await screen.findByText('No active alerts');
    routes['/api/alerts'] = () => new Promise<Response>(() => {});
    fireEvent.click(screen.getByRole('button', { name: 'Resolved' }));
    expect(screen.queryByText(/No alerts/)).toBeNull();
    expect(screen.getByText('Loading alerts…')).toBeTruthy();
  });

  it('removes alerts from the screen once the session has ended', async () => {
    const routes: Record<string, Response> = {
      '/api/alerts': json({ items: [alert()] }), '/api/alerts/trend': json({ items: [] }),
    };
    mockApi(routes);
    render(<AlertsPage alertsSummary={null} onOpenAuth={noop} />);
    await screen.findAllByText('Possible port scan');
    routes['/api/alerts'] = json({}, 401);
    fireEvent.click(screen.getByRole('button', { name: 'Refresh alerts' }));
    expect(await screen.findByText('Sign in to see alerts')).toBeTruthy();
    expect(screen.queryByText('Possible port scan')).toBeNull();
  });

  it('keeps known alerts on screen when a refresh fails', async () => {
    const routes: Record<string, Response> = {
      '/api/alerts': json({ items: [alert()] }), '/api/alerts/trend': json({ items: [] }),
    };
    mockApi(routes);
    render(<AlertsPage alertsSummary={null} onOpenAuth={noop} />);
    await screen.findAllByText('Possible port scan');
    routes['/api/alerts'] = json({}, 500);
    fireEvent.click(screen.getByRole('button', { name: 'Refresh alerts' }));
    expect(await screen.findByText(/Showing the last alerts that loaded/)).toBeTruthy();
    expect(screen.getAllByText('Possible port scan').length).toBeGreaterThan(0);
  });
});

describe('stale and missing readings', () => {
  it('warns that the connection list is old when scans fail', async () => {
    mockApi({ '/api/connections': json({ items: [], total: 0, count: 0 }) });
    const summary: ConnectionSummary = {
      status: 'STALE', error: 'Access to the connection table was denied.', total: 9, tcp: 9, udp: 0, established: 1,
      listening: 8, time_wait: 0, close_wait: 0, other: 0, last_scan_utc: null, scan_duration_ms: 1,
    };
    render(<ConnectionsPage connectionSummary={summary} onOpenAuth={noop} />);
    expect((await screen.findByRole('alert')).textContent).toMatch(/out of date.*denied/);
  });

  it('shows unknown memory, disk and throughput as a dash, never as zero', () => {
    const { system, network } = sample();
    system.memory.usage_percent = null;
    system.disk.usage_percent = null;
    render(
      <MetricBanner
        system={system} latency={null} isOffline={false} liveChartPoints={[]}
        network={{ ...network, status: 'STALE', download_mbps: null, upload_mbps: null }}
      />,
    );
    expect(screen.getAllByText('no reading')).toHaveLength(4);
    expect(screen.queryByText('0%')).toBeNull();
    expect(screen.queryByText('null%')).toBeNull();
  });

  it('warns when packet capture has stopped, without announcing the changing counter', async () => {
    mockApi({
      '/api/protocols/current': json({ status: 'STALE', total_packets: 0 }),
      '/api/protocols/history': json({ items: [] }),
    });
    const summary = { status: 'STALE', limitation_reason: 'No capture window for 41 s.' } as ProtocolSummary;
    render(<ProtocolsPage protocolSummary={summary} onOpenAuth={noop} />);
    const notice = await screen.findByRole('alert');
    expect(notice.textContent).toMatch(/has stopped delivering data.*41 s/);
    expect(screen.getByText('No capture window for 41 s.').getAttribute('aria-hidden')).toBe('true');
  });

  it('breaks history charts where nothing was recorded', () => {
    const point = (bucket_ts: number) => ({ bucket_ts, download_mbps: 1 }) as TimeSeriesPoint;
    const series = { bucket_seconds: 60, points: [0, 60, 600, 660].map(point) } as TimeSeriesResponse;
    expect(withGaps(series).map(p => [p.bucket_ts, p.download_mbps])).toEqual([
      [0, 1], [60, 1], [120, undefined], [600, 1], [660, 1],
    ]);
  });

  it('tells an empty range from a failed load', async () => {
    mockApi({
      '/api/analytics/coverage': json({ generated_at_utc: '', tables: [] }),
      '/api/analytics/timeseries': json({
        from_ts: 0, to_ts: 600, from_utc: '', to_utc: '', bucket_seconds: 60, point_count: 0, metrics: [], points: [],
      }),
    });
    render(<HistoryPage onOpenAuth={noop} />);
    expect(await screen.findByText('No network data in selected range')).toBeTruthy();
    expect(screen.queryByText(/Couldn't load/)).toBeNull();
  });
});

describe('ConnectionBanner', () => {
  const props = { nextRetryAt: null, lastMessageTime: null, onSignIn: noop, onRetry: noop };

  it('is hidden while everything works', () => {
    const { container } = render(<ConnectionBanner {...props} connState="LIVE" connIssue={null} storageOk />);
    expect(container.childElementCount).toBe(0);
  });

  it('explains that history and alerts are paused when storage fails', () => {
    render(<ConnectionBanner {...props} connState="LIVE" connIssue={null} storageOk={false} />);
    expect(screen.getByRole('status').textContent).toMatch(/aren't being saved.*History and alerts are paused/);
  });

  it.each([['DELAYED', null], ['OFFLINE', 'stalled']] as const)(
    'shows both problems when storage fails and the stream is %s', (connState, connIssue) => {
      render(<ConnectionBanner {...props} connState={connState} connIssue={connIssue} storageOk={false} />);
      expect(screen.getByRole('status').textContent).toMatch(/(delayed|stream stopped).*can't write to its database/);
      expect(screen.getByRole('button', { name: 'Reconnect' })).toBeTruthy();
    },
  );

  it('stays up while a retry is running', () => {
    render(<ConnectionBanner {...props} connState="CONNECTING" connIssue="unreachable" storageOk />);
    expect(screen.getByText("Can't reach the NetWatch backend.")).toBeTruthy();
  });

  it('says how long a stalled stream has been silent', () => {
    vi.useFakeTimers();
    render(<ConnectionBanner {...props} lastMessageTime={Date.now() - 12_000} connState="OFFLINE" connIssue="stalled" storageOk />);
    expect(within(screen.getByRole('status')).getByText('No update for 12s.')).toBeTruthy();
  });
});

describe('ErrorBoundary', () => {
  const Broken = () => { throw new Error('boom'); };

  it('contains a crash and clears when the view changes', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const view = (page: string, child: React.ReactNode) => (
      <><p>Sidebar</p><ErrorBoundary key={page} subject="This page">{child}</ErrorBoundary></>
    );
    const { rerender } = render(view('a', <Broken />));
    expect(screen.getByText("This page couldn't be shown")).toBeTruthy();
    expect(screen.getByText('Sidebar')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Reload' })).toBeTruthy();
    await act(async () => rerender(view('b', <p>Fine</p>)));
    expect(screen.getByText('Fine')).toBeTruthy();
  });
});
