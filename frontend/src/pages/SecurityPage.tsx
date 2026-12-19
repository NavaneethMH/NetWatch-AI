import React, { useState } from 'react';
import { AlertCircle, Check, KeyRound, LogOut, ShieldCheck, ShieldOff } from 'lucide-react';
import { isTimeout } from '../utils/loadError';
import { AuthError, logout, logoutAll } from '../utils/auth';
import type { SessionStatus } from '../utils/auth';

interface SecurityPageProps {
  session: SessionStatus;
  /** True until the first session check has answered. */
  checking: boolean;
  onOpenAuth: () => void;
  /** Called after this page signs the browser out, so the app can refresh. */
  onSignedOut: () => void;
}

const formatDuration = (seconds: number): string => {
  if (seconds % 3600 === 0) {
    const h = seconds / 3600;
    return `${h} hour${h === 1 ? '' : 's'}`;
  }
  if (seconds % 60 === 0) {
    const m = seconds / 60;
    return `${m} minute${m === 1 ? '' : 's'}`;
  }
  return `${seconds} seconds`;
};

type EverywhereState = 'idle' | 'confirming' | 'working' | 'error';

/** One line of the setup reference: a backend/.env setting and what it does. */
const Setting: React.FC<{ name: string; children: React.ReactNode }> = ({ name, children }) => (
  <div className="noc-sec-setting">
    <dt><code>{name}</code></dt>
    <dd>{children}</dd>
  </div>
);

export const SecurityPage: React.FC<SecurityPageProps> = ({ session, checking, onOpenAuth, onSignedOut }) => {
  const [signingOut, setSigningOut] = useState(false);
  const [signOutError, setSignOutError] = useState('');
  const [everywhere, setEverywhere] = useState<EverywhereState>('idle');
  const [everywhereError, setEverywhereError] = useState('');

  const signedIn = session.authenticated;

  const handleSignOut = async () => {
    setSigningOut(true);
    setSignOutError('');
    try {
      await logout();
      onSignedOut();
    } catch (err) {
      setSignOutError(
        isTimeout(err)
          ? "The backend didn't answer in time, so you may still be signed in. Try again."
          : `You are still signed in. ${
          err instanceof AuthError
            ? err.message
            : "Can't reach the backend. Check that it is running, then try again."
        }`
      );
    } finally {
      setSigningOut(false);
    }
  };

  const handleSignOutEverywhere = async () => {
    setEverywhere('working');
    try {
      await logoutAll();
      setEverywhere('idle');
      onSignedOut();
    } catch (err) {
      setEverywhere('error');
      setEverywhereError(
        err instanceof AuthError && err.status === 401
          ? 'Your session has already ended. Sign in, then try again.'
          : err instanceof AuthError
            ? err.message
            : isTimeout(err)
              ? "The backend didn't answer in time, so sessions may or may not have ended. Try again."
              : "Can't reach the backend. Check that it is running, then try again."
      );
    }
  };

  const method =
    session.authMethod === 'cookie'
      ? 'Session cookie (HttpOnly, unreadable by page scripts)'
      : session.authMethod === 'header'
        ? 'Key sent as a request header'
        : '—';

  return (
    <div className="page-container">
      <div className="page-header">
        <div className="page-header__left">
          <ShieldCheck size={20} className="page-icon" aria-hidden="true" />
          <div>
            <h1 className="page-title">Security</h1>
            <p className="page-subtitle">Your operator session, and how sign-in is set up on this server.</p>
          </div>
        </div>
      </div>

      <section className="noc-panel" aria-labelledby="sec-browser-title">
        <div className="noc-panel-header">
          <h2 className="noc-panel-title" id="sec-browser-title">This browser</h2>
          {!checking && (
            <span className={`noc-status-badge ${signedIn ? 'badge-live' : 'badge-offline'}`}>
              {signedIn ? <Check size={12} aria-hidden="true" /> : <ShieldOff size={12} aria-hidden="true" />}
              {signedIn ? 'Signed in' : 'Signed out'}
            </span>
          )}
        </div>

        {checking ? (
          <p className="noc-sec-text">Checking your session…</p>
        ) : signedIn ? (
          <>
            <dl className="noc-sec-facts">
              <div>
                <dt>Signed in with</dt>
                <dd>{method}</dd>
              </div>
              <div>
                <dt>Session length</dt>
                <dd>
                  {session.expiresIn ? `${formatDuration(session.expiresIn)} from sign-in` : 'Ends when the key is no longer sent'}
                </dd>
              </div>
              <div>
                <dt>Two-factor sign-in</dt>
                <dd className={session.mfaRequired ? 'noc-sec-on' : 'noc-sec-off'}>
                  {session.mfaRequired === null ? '—' : session.mfaRequired ? 'On' : 'Off'}
                </dd>
              </div>
            </dl>
            <div aria-live="polite">
              {signOutError && (
                <div className="noc-notice tone-critical" style={{ marginTop: '12px' }}>
                  <AlertCircle size={14} aria-hidden="true" />
                  <span>{signOutError}</span>
                </div>
              )}
            </div>
            <div className="noc-sec-actions">
              <button type="button" className="noc-btn-secondary" onClick={handleSignOut} disabled={signingOut}>
                <LogOut size={13} aria-hidden="true" />
                {signingOut ? 'Signing out…' : 'Sign out'}
              </button>
            </div>
          </>
        ) : (
          <>
            <p className="noc-sec-text">
              Sign in with the operator key to see live data, rescan the network and acknowledge alerts.
            </p>
            <div className="noc-sec-actions">
              <button type="button" className="noc-btn-primary" onClick={onOpenAuth}>
                <KeyRound size={13} aria-hidden="true" /> Sign in
              </button>
            </div>
          </>
        )}
      </section>

      <section className="noc-panel" aria-labelledby="sec-all-title">
        <div className="noc-panel-header">
          <h2 className="noc-panel-title" id="sec-all-title">Every browser and device</h2>
        </div>
        <p className="noc-sec-text">
          Signing out everywhere ends every operator session at once, including this one. Use it if a
          device is lost or someone else may have signed in.
        </p>

        <div aria-live="polite">
          {everywhere === 'confirming' && (
            <div className="noc-notice tone-warning noc-sec-confirm" role="alertdialog" aria-labelledby="sec-confirm-text">
              <AlertCircle size={14} aria-hidden="true" />
              <div>
                <p id="sec-confirm-text">
                  Sign out every browser and device? Everyone, including you, will need the operator key to sign back in.
                </p>
                <div className="noc-sec-actions">
                  <button type="button" className="noc-btn-secondary" onClick={() => setEverywhere('idle')}>
                    Cancel
                  </button>
                  <button type="button" className="noc-btn-secondary noc-btn-danger-text" onClick={handleSignOutEverywhere}>
                    Sign out everywhere
                  </button>
                </div>
              </div>
            </div>
          )}
          {everywhere === 'error' && (
            <div className="noc-notice tone-critical">
              <AlertCircle size={14} aria-hidden="true" />
              <span>{everywhereError}</span>
            </div>
          )}
        </div>

        {everywhere !== 'confirming' && (
          <div className="noc-sec-actions">
            <button
              type="button"
              className="noc-btn-secondary noc-btn-danger-text"
              onClick={() => setEverywhere('confirming')}
              disabled={!signedIn || everywhere === 'working'}
            >
              <LogOut size={13} aria-hidden="true" />
              {everywhere === 'working' ? 'Signing out everywhere…' : 'Sign out everywhere'}
            </button>
            {!signedIn && !checking && <span className="noc-field__hint">Sign in first.</span>}
          </div>
        )}
      </section>

      <section className="noc-panel" aria-labelledby="sec-setup-title">
        <div className="noc-panel-header">
          <h2 className="noc-panel-title" id="sec-setup-title">Setup</h2>
        </div>
        <p className="noc-sec-text">
          These settings live in <code>backend/.env</code>. Restart the backend after changing any of them.
        </p>
        <dl className="noc-sec-settings">
          <Setting name="NETWATCH_API_KEY">
            The operator key everyone signs in with. Changing it signs out every session.
          </Setting>
          <Setting name="NETWATCH_TOTP_SECRET">
            Turns on two-factor sign-in. Add the same secret to an authenticator app, then enter its
            6-digit code when signing in.
          </Setting>
          <Setting name="NETWATCH_SESSION_TTL">
            How long a sign-in lasts, in seconds. The default, 28800, is 8 hours.
          </Setting>
          <Setting name="NETWATCH_LOGIN_MAX_ATTEMPTS">
            Wrong keys allowed from one address before it is locked out for{' '}
            <code>NETWATCH_LOGIN_LOCKOUT_SECONDS</code> (default 5 attempts, 15 minutes). Browsers that
            have signed in before are counted separately.
          </Setting>
          <Setting name="NETWATCH_HOST">
            Keep <code>127.0.0.1</code>. Other devices on your network open the dashboard through the
            frontend, which forwards requests to the backend. Use <code>0.0.0.0</code> only if other machines
            must call the API directly, and turn on HTTPS first.
          </Setting>
          <Setting name="NETWATCH_SSL_CERTFILE / NETWATCH_SSL_KEYFILE">
            Set both to serve the backend over HTTPS.
          </Setting>
        </dl>
      </section>
    </div>
  );
};
