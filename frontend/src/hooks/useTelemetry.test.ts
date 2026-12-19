import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FakeSocket, json, mockApi, requestsTo, sample } from '../test/helpers';
import { useTelemetry } from './useTelemetry';

const TICKET = '/api/auth/ws-ticket';
const ticket = () => json({ ticket: 'single-use', expires_in: 30 });

const advance = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
const receive = (message: Parameters<FakeSocket['send']>[0], socket = FakeSocket.last) =>
  act(async () => socket.send(message));

async function connected() {
  const hook = renderHook(() => useTelemetry());
  await advance(0);
  await act(async () => FakeSocket.last.open());
  await receive(sample({ type: 'snapshot' }));
  return hook;
}

beforeEach(() => {
  vi.useFakeTimers();
});

describe('useTelemetry', () => {
  it('connects with a ticket and goes live on the first message', async () => {
    mockApi({ [TICKET]: ticket });
    const { result } = renderHook(() => useTelemetry());
    expect(result.current.connState).toBe('CONNECTING');
    await advance(0);
    expect(FakeSocket.last.url).toContain('/ws/telemetry?ticket=single-use');
    await act(async () => FakeSocket.last.open());
    expect(result.current.connState).toBe('CONNECTING'); // open, but nothing received yet
    await receive(sample());
    expect(result.current.connState).toBe('LIVE');
    expect(result.current.systemData?.memory.usage_percent).toBe(50);
  });

  it('asks for sign-in instead of retrying when the ticket is refused', async () => {
    const api = mockApi({ [TICKET]: json({ detail: 'no' }, 401) });
    const { result } = renderHook(() => useTelemetry());
    await advance(60_000);
    expect(result.current.connIssue).toBe('auth');
    expect(requestsTo(api, TICKET)).toHaveLength(1);
    expect(FakeSocket.all).toHaveLength(0);
  });

  it('stops and asks for sign-in when the session ends', async () => {
    mockApi({ [TICKET]: ticket });
    const { result } = await connected();
    await act(async () => FakeSocket.last.drop(1008));
    await advance(60_000);
    expect(result.current.connState).toBe('OFFLINE');
    expect(result.current.connIssue).toBe('auth');
    expect(FakeSocket.all).toHaveLength(1);
  });

  it('retries with growing pauses, then recovers', async () => {
    const api = mockApi({ [TICKET]: json({}, 502) });
    const { result } = renderHook(() => useTelemetry());
    await advance(0);
    expect(result.current.connIssue).toBe('unreachable');
    await advance(999);
    expect(requestsTo(api, TICKET)).toHaveLength(1);
    await advance(1);
    expect(requestsTo(api, TICKET)).toHaveLength(2);
    await advance(1999);
    expect(requestsTo(api, TICKET)).toHaveLength(2);

    mockApi({ [TICKET]: ticket });
    await advance(1);
    await act(async () => FakeSocket.last.open());
    await receive(sample());
    expect(result.current.connState).toBe('LIVE');
    expect(result.current.connIssue).toBeNull();
  });

  it('goes from delayed to offline when samples stop, and back when they resume', async () => {
    mockApi({ [TICKET]: ticket });
    const { result } = await connected();
    await advance(6_000);
    expect(result.current.connState).toBe('DELAYED');
    await advance(5_000);
    expect(result.current.connState).toBe('OFFLINE');
    expect(result.current.connIssue).toBe('stalled');
    await receive(sample());
    expect(result.current.connState).toBe('LIVE');
    expect(result.current.connIssue).toBeNull();
  });

  it('replaces a socket that has gone silent', async () => {
    mockApi({ [TICKET]: ticket });
    await connected();
    const dead = FakeSocket.last;
    await advance(23_000);
    expect(dead.readyState).toBe(FakeSocket.CLOSED);
    expect(FakeSocket.all).toHaveLength(2);
  });

  it('gives up on a handshake that never completes', async () => {
    mockApi({ [TICKET]: ticket });
    renderHook(() => useTelemetry());
    await advance(0);
    expect(FakeSocket.last.readyState).toBe(FakeSocket.CONNECTING);
    await advance(23_000);
    expect(FakeSocket.all).toHaveLength(2);
  });

  it('retries quickly again after a recovery', async () => {
    const api = mockApi({ [TICKET]: json({}, 502) });
    const { result } = renderHook(() => useTelemetry());
    await advance(20_000); // long enough for the pause to reach its maximum
    mockApi({ [TICKET]: ticket });
    await advance(10_000);
    await act(async () => FakeSocket.last.open());
    await receive(sample());
    expect(result.current.connState).toBe('LIVE');
    const sockets = FakeSocket.all.length;
    await act(async () => FakeSocket.last.drop());
    await advance(1_000);
    expect(FakeSocket.all).toHaveLength(sockets + 1);
    expect(api).toHaveBeenCalled();
  });

  it('does not present an old snapshot as live', async () => {
    mockApi({ [TICKET]: ticket });
    const { result } = renderHook(() => useTelemetry());
    await advance(0);
    await act(async () => FakeSocket.last.open());
    const before = Date.now();
    await receive(sample({ type: 'snapshot', age_seconds: 300 }));
    expect(result.current.connState).toBe('OFFLINE');
    expect(result.current.connIssue).toBe('stalled');
    expect(result.current.lastMessageTime).toBe(before - 300_000);
  });

  it('opens nothing after the page is gone', async () => {
    let answer: (r: Response) => void = () => {};
    mockApi({ [TICKET]: () => new Promise<Response>(resolve => { answer = resolve; }) });
    const pending = renderHook(() => useTelemetry());
    await advance(0);
    pending.unmount();
    answer(ticket());
    await advance(60_000);
    expect(FakeSocket.all).toHaveLength(0);

    mockApi({ [TICKET]: ticket });
    const live = await connected();
    live.unmount();
    await advance(60_000);
    expect(FakeSocket.all).toHaveLength(1);
    expect(FakeSocket.last.readyState).toBe(FakeSocket.CLOSED);
  });

  it('drops an attempt from before the sign-in', async () => {
    let refuse: (r: Response) => void = () => {};
    mockApi({ [TICKET]: () => new Promise<Response>(resolve => { refuse = resolve; }) });
    const { result } = renderHook(() => useTelemetry());
    await advance(0);

    mockApi({ [TICKET]: ticket });
    await act(async () => result.current.reconnect());
    await advance(0);
    await act(async () => FakeSocket.last.open());
    await receive(sample());
    refuse(json({}, 401)); // the late answer to the first request
    await advance(0);
    expect(result.current.connState).toBe('LIVE');
    expect(result.current.connIssue).toBeNull();
    expect(FakeSocket.all).toHaveLength(1);
  });

  it('reports when readings are not being saved', async () => {
    mockApi({ [TICKET]: ticket });
    const { result } = await connected();
    expect(result.current.storageOk).toBe(true);
    await receive(sample({ storage_ok: false }));
    expect(result.current.storageOk).toBe(false);
    expect(result.current.connState).toBe('LIVE');
    await receive(sample({ storage_ok: true }));
    expect(result.current.storageOk).toBe(true);
  });

  it('ignores repeated samples and broken messages', async () => {
    mockApi({ [TICKET]: ticket });
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const { result } = await connected();
    const message = sample();
    await receive(message);
    await receive(message);
    await act(async () => FakeSocket.last.onmessage?.({ data: '{not json' }));
    expect(result.current.liveChartPoints).toHaveLength(1);
    expect(result.current.connState).toBe('LIVE');
  });

  it('draws a pause as a gap and keeps a bounded history', async () => {
    mockApi({ [TICKET]: ticket });
    const { result } = await connected();
    const at = (timestamp: number) => sample({ network: { ...sample().network, timestamp } });
    await receive(at(1000));
    await receive(at(1002));
    await receive(at(1060));
    expect(result.current.liveChartPoints.map(p => p.download)).toEqual([1.5, 1.5, null, 1.5]);
    for (let i = 0; i < 80; i++) await receive(at(1062 + i * 2));
    expect(result.current.liveChartPoints).toHaveLength(60);
  });

  it('keeps unchanged summaries identical, so pages using them do not render again', async () => {
    mockApi({ [TICKET]: ticket });
    const { result } = await connected();
    const devices = { online: 3, known: 5, discovery_status: 'IDLE', last_scan_utc: 'x' };
    await receive(sample({ devices }));
    const first = result.current.deviceSummary;
    await receive(sample({ devices: { ...devices } }));
    expect(result.current.deviceSummary).toBe(first);
    await receive(sample({ devices: { ...devices, online: 4 } }));
    expect(result.current.deviceSummary?.online).toBe(4);
  });
});
