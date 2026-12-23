import { act, render, screen } from '@testing-library/react';
import { beforeAll, expect, it, vi } from 'vitest';
import App from '../App';
import { FakeSocket, json, mockApi, sample } from './helpers';

// The Overview page loads its chart, and with it Recharts' ~5,700 files, on demand.
// Inside the test that load would count against its 5 s limit, and the first read of
// those files on a cold machine can take over 10 s. Load it here, with its own limit,
// so the test times only what it checks: how stale readings are shown.
beforeAll(async () => {
  await import('../components/charts/ThroughputChart');
}, 60_000);

it('keeps old readings marked as old for as long as the backend does not answer', async () => {
  vi.useFakeTimers();
  const advance = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
  const routes: Record<string, Response | (() => Promise<Response>)> = {
    '/api/auth/session': json({ auth_method: 'cookie' }),
    '/api/auth/ws-ticket': json({ ticket: 't' }),
  };
  mockApi(routes);
  render(<App />);
  await advance(0);
  await act(async () => FakeSocket.last.open());
  await act(async () => FakeSocket.last.send(sample()));
  const metrics = () => screen.getByRole('region', { name: 'Live host and network metrics' });
  expect(metrics().className).not.toContain('is-stale');

  // Every reconnect now hangs on its first request.
  routes['/api/auth/ws-ticket'] = () => new Promise<Response>(() => {});
  await act(async () => FakeSocket.last.drop());
  for (let second = 0; second < 30; second++) {
    expect(metrics().className).toContain('is-stale');
    expect(screen.getByText("Can't reach the NetWatch backend.")).toBeTruthy();
    await advance(1_000);
  }
});
