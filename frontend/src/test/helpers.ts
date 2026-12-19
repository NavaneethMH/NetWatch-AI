import { vi } from 'vitest';
import type { WebSocketTelemetryMessage } from '../types/telemetry';

/** Stand-in for the browser's WebSocket that the test drives by hand. */
export class FakeSocket {
  static all: FakeSocket[] = [];
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSED = 3;
  static get last() {
    return FakeSocket.all.at(-1)!;
  }

  readyState = FakeSocket.CONNECTING;
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: ((event: { code: number }) => void) | null = null;
  onerror: (() => void) | null = null;
  url: string;

  constructor(url: string) {
    this.url = url;
    FakeSocket.all.push(this);
  }

  open() {
    this.readyState = FakeSocket.OPEN;
    this.onopen?.();
  }

  send(message: Partial<WebSocketTelemetryMessage>) {
    this.onmessage?.({ data: JSON.stringify(message) });
  }

  /** The server or the network ends the connection. */
  drop(code = 1006) {
    this.readyState = FakeSocket.CLOSED;
    this.onclose?.({ code });
  }

  /** The page closes it. */
  close() {
    if (this.readyState !== FakeSocket.CLOSED) this.drop(1000);
  }
}

export const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

type Answer = Response | Promise<Response> | (() => Response | Promise<Response>);

/**
 * Answers requests by path prefix; the longest match wins. Unknown paths get 404.
 * Returns the mock, so a test can inspect the calls or change the routes.
 */
export function mockApi(routes: Record<string, Answer>) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    const key = Object.keys(routes).filter(k => path.startsWith(k)).sort((a, b) => b.length - a.length)[0];
    const answer = key === undefined ? json({ detail: 'Not Found' }, 404) : routes[key];
    const response = Promise.resolve(typeof answer === 'function' ? answer() : answer);
    const { signal } = init ?? {};
    if (!signal) return (await response).clone();
    const aborted = new Promise<never>((_, reject) => {
      if (signal.aborted) reject(signal.reason);
      signal.addEventListener('abort', () => reject(signal.reason));
    });
    return (await Promise.race([response, aborted])).clone();
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

export const requestsTo = (mock: ReturnType<typeof mockApi>, prefix: string) =>
  mock.mock.calls.filter(([input]) => String(input).startsWith(prefix));

let samples = 0;

/** One live message with made-up readings. */
export function sample(overrides: Partial<WebSocketTelemetryMessage> = {}): WebSocketTelemetryMessage {
  samples += 1;
  return {
    type: 'telemetry',
    sample_id: `sample-${samples}`,
    timestamp_utc: '2026-01-01T00:00:00Z',
    system: {
      timestamp: 0, timestamp_iso: '', system_uptime_seconds: 3600, boot_time_timestamp: 0,
      cpu: { usage_percent: 12, is_ready: true, core_count_logical: 8, core_count_physical: 4 },
      memory: { usage_percent: 50, total_bytes: 16e9, used_bytes: 8e9, available_bytes: 8e9 },
      disk: { usage_percent: 40, total_bytes: 1e12, used_bytes: 4e11, free_bytes: 6e11, mount_point: 'C:\\' },
      network_totals: {
        bytes_sent: 1, bytes_recv: 1, packets_sent: 1, packets_recv: 1, errin: 0, errout: 0, dropin: 0, dropout: 0,
      },
      interfaces: [], collector_status: 'OK', unavailable_fields: [],
    },
    network: {
      timestamp: Date.now() / 1000, timestamp_iso: '', status: 'LIVE', download_mbps: 1.5, upload_mbps: 0.5,
      bytes_recv_total: 1, bytes_sent_total: 1, packets_recv_total: 1, packets_sent_total: 1,
      sample_interval_seconds: 1, interfaces: [],
    },
    alerts_summary: {
      total_active: 0, open_count: 0, acknowledged_count: 0, critical_count: 0, warning_count: 0, info_count: 0,
    } as WebSocketTelemetryMessage['alerts_summary'],
    ...overrides,
  };
}
