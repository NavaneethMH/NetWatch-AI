import { act, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import App from '../App';
import { FakeSocket, json, mockApi, sample } from './helpers';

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
