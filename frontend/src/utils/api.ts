const apiBaseUrl = (import.meta.env.VITE_API_BASE_URL ?? '')
    .trim()
    .replace(/\/+$/, '');

export function apiUrl(path: string): string {
    const normalizedPath = path.startsWith('/') ? path : `/${path}`;
    return `${apiBaseUrl}${normalizedPath}`;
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
