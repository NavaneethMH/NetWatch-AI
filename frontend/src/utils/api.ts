const apiBaseUrl = (import.meta.env.VITE_API_BASE_URL ?? '')
    .trim()
    .replace(/\/+$/, '');

/** Long enough for a week-long report, short enough to notice a hung backend. */
const REQUEST_TIMEOUT_MS = 15_000;

export function apiUrl(path: string): string {
    const normalizedPath = path.startsWith('/') ? path : `/${path}`;
    return `${apiBaseUrl}${normalizedPath}`;
}

/**
 * Every API request goes through here. It sends the session cookie and gives up
 * after a timeout, so a backend that accepts connections but never answers shows
 * an error instead of loading forever. The timeout also covers reading the body.
 */
export function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
    const timeout = AbortSignal.timeout(REQUEST_TIMEOUT_MS);
    return fetch(apiUrl(path), {
        credentials: 'include',
        ...init,
        signal: init.signal ? AbortSignal.any([init.signal, timeout]) : timeout,
    });
}

/**
 * Build the telemetry WebSocket URL.
 *
 * Browsers cannot set custom headers on a WebSocket handshake, so the caller
 * passes a short-lived, single-use ticket obtained from `/api/auth/ws-ticket`.
 * The long-lived operator key is never placed in the URL.
 */
export function telemetryWebSocketUrl(ticket?: string | null): string {
    const baseUrl = apiBaseUrl || window.location.origin;

    const websocketBase = baseUrl
        .replace(/^https:/i, 'wss:')
        .replace(/^http:/i, 'ws:');

    const separator = websocketBase.includes('?') ? '&' : '?';
    const query = ticket ? `${separator}ticket=${encodeURIComponent(ticket)}` : '';
    return `${websocketBase}/ws/telemetry${query}`;
}
