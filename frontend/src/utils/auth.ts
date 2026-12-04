/**
 * Operator API key storage for browser operations.
 *
 * The key is kept in `sessionStorage` (not `localStorage`, not a cookie):
 *   - scoped to a single tab and cleared when the tab closes,
 *   - survives reloads so the authenticated WebSocket can reconnect,
 *   - never sent automatically on cross-site requests (no CSRF surface).
 *
 * It is still a bearer credential: XSS could read it. Never render untrusted
 * HTML and rotate the key if a browser profile is shared or compromised.
 * If not present, returns null. Never stores secrets in bundles or build vars.
 */
export function getOperatorKey(): string | null {
  try {
    return sessionStorage.getItem('netwatch_operator_key');
  } catch {
    return null;
  }
}

export function setOperatorKey(key: string): void {
  try {
    sessionStorage.setItem('netwatch_operator_key', key);
  } catch {
    // Ignore storage errors in restricted contexts
  }
}

export function getAuthHeaders(): HeadersInit {
  const key = getOperatorKey();
  if (key) {
    return { 'X-NetWatch-Key': key };
  }
  return {};
}
