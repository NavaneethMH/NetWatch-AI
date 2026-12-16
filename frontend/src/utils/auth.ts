/**
 * Operator session helpers.
 *
 * The raw operator key is never persisted in the browser. It is exchanged once
 * via `POST /api/auth/session` for a signed, HttpOnly session cookie that
 * JavaScript cannot read (so XSS cannot exfiltrate it). WebSocket handshakes use
 * short-lived, single-use tickets instead of placing the key in the URL, keeping
 * secrets out of proxy logs, browser history, and referrer headers.
 */
import { apiUrl } from './api';

export type AuthMethod = 'cookie' | 'header' | null;

export interface SessionStatus {
  authenticated: boolean;
  authMethod: AuthMethod;
  /** Configured session length in seconds (not the time remaining). */
  expiresIn: number | null;
  /** Whether sign-in needs a one-time code. Known only while signed in. */
  mfaRequired: boolean | null;
}

const SESSION_ENDPOINT = '/api/auth/session';
const WS_TICKET_ENDPOINT = '/api/auth/ws-ticket';

const UNAUTHENTICATED: SessionStatus = {
  authenticated: false,
  authMethod: null,
  expiresIn: null,
  mfaRequired: null,
};

export class AuthError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = 'AuthError';
    this.status = status;
  }
}

function sessionStatusFrom(data: any): SessionStatus {
  return {
    authenticated: true,
    authMethod: (data?.auth_method as AuthMethod) ?? null,
    expiresIn: typeof data?.expires_in === 'number' ? data.expires_in : null,
    mfaRequired: typeof data?.mfa_required === 'boolean' ? data.mfa_required : null,
  };
}

async function readDetail(res: Response): Promise<string> {
  try {
    const body = await res.json();
    if (typeof body?.detail === 'string') return body.detail;
  } catch {
    // Fall through to a generic message.
  }
  return `HTTP ${res.status}`;
}

/**
 * Exchange the operator key for an HttpOnly session cookie.
 * `totpCode` is required only when the server has NETWATCH_TOTP_SECRET set.
 */
export async function loginWithKey(key: string, totpCode?: string): Promise<SessionStatus> {
  const body: Record<string, string> = { api_key: key.trim() };
  const code = totpCode?.replace(/\s+/g, '');
  if (code) body.totp_code = code;
  const res = await fetch(apiUrl(SESSION_ENDPOINT), {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    throw new AuthError(await readDetail(res), res.status);
  }
  return sessionStatusFrom(await res.json());
}

/** Check whether the browser currently holds a valid session cookie. */
export async function checkSession(): Promise<SessionStatus> {
  try {
    const res = await fetch(apiUrl(SESSION_ENDPOINT), {
      method: 'GET',
      credentials: 'include',
    });
    if (!res.ok) return UNAUTHENTICATED;
    return sessionStatusFrom(await res.json());
  } catch {
    return UNAUTHENTICATED;
  }
}

/**
 * Validate a candidate key without creating a session.
 * The explicit header is authoritative, so this works even while logged in.
 */
export async function checkKey(key: string): Promise<SessionStatus> {
  const res = await fetch(apiUrl(SESSION_ENDPOINT), {
    method: 'GET',
    credentials: 'include',
    headers: { 'X-NetWatch-Key': key.trim() },
  });
  if (!res.ok) {
    throw new AuthError(await readDetail(res), res.status);
  }
  return sessionStatusFrom(await res.json());
}

/**
 * End this browser's session on the server. Throws when that did not happen:
 * the session is then still usable, so the UI must not claim otherwise.
 */
export async function logout(): Promise<void> {
  const res = await fetch(apiUrl(SESSION_ENDPOINT), {
    method: 'DELETE',
    credentials: 'include',
  });
  if (!res.ok) {
    throw new AuthError(await readDetail(res), res.status);
  }
}

/**
 * Revoke every operator session on the server, in every browser and device,
 * including this one. Throws AuthError when the server refuses.
 */
export async function logoutAll(): Promise<void> {
  const res = await fetch(apiUrl('/api/auth/logout-all'), {
    method: 'POST',
    credentials: 'include',
  });
  if (!res.ok) {
    throw new AuthError(await readDetail(res), res.status);
  }
}

export interface WsTicketResult {
  ticket: string | null;
  /** 'auth': the server refused us (sign in). 'unreachable': no usable answer. */
  problem: 'auth' | 'unreachable' | null;
}

/**
 * Obtain a short-lived, single-use ticket for the WebSocket handshake, and say
 * why when there is none. A refused WebSocket handshake surfaces in browsers
 * only as a generic close, so this request is where "not signed in" and
 * "backend down" can be told apart.
 */
export async function requestWsTicket(): Promise<WsTicketResult> {
  try {
    const res = await fetch(apiUrl(WS_TICKET_ENDPOINT), {
      method: 'POST',
      credentials: 'include',
    });
    if (res.status === 401 || res.status === 403) return { ticket: null, problem: 'auth' };
    if (!res.ok) return { ticket: null, problem: 'unreachable' };
    const data = await res.json();
    return typeof data?.ticket === 'string'
      ? { ticket: data.ticket, problem: null }
      : { ticket: null, problem: 'unreachable' };
  } catch {
    return { ticket: null, problem: 'unreachable' };
  }
}

/**
 * Kept for backwards compatibility with page-level fetches.
 *
 * Authentication now rides on the HttpOnly cookie, so no custom headers are
 * required; browsers attach same-origin cookies automatically. Cross-origin
 * deployments must enable credentialed CORS and send `credentials: 'include'`.
 */
export function getAuthHeaders(): HeadersInit {
  return {};
}
