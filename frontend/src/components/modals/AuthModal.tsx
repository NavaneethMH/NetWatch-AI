import React, { useEffect, useId, useRef, useState } from 'react';
import { Key, Check, X, Eye, EyeOff, AlertCircle, LogOut, Loader2 } from 'lucide-react';
import { isTimeout } from '../../utils/loadError';
import {
  AuthError,
  checkSession,
  loginWithKey,
  logout,
} from '../../utils/auth';

interface AuthModalProps {
  isOpen: boolean;
  onClose: () => void;
  onSaved?: (authenticated: boolean) => void;
}

type Status = 'IDLE' | 'WORKING' | 'VALID' | 'INVALID';

const describeError = (err: unknown): string => {
  if (err instanceof AuthError) {
    if (err.status === 401) return "That key doesn't match the server's key. Check for extra spaces.";
    if (err.status === 403) return 'The server has no NETWATCH_API_KEY set. Add it to backend/.env and restart the backend.';
    if (err.status === 429) return 'Too many attempts. Wait a minute, then try again.';
    return err.message;
  }
  return "Can't reach the backend. Check that it is running, then try again.";
};

export const AuthModal: React.FC<AuthModalProps> = ({ isOpen, onClose, onSaved }) => {
  const [apiKey, setApiKey] = useState('');
  const [totpCode, setTotpCode] = useState('');
  const [showKey, setShowKey] = useState(false);
  const [status, setStatus] = useState<Status>('IDLE');
  const [message, setMessage] = useState('');
  const [sessionActive, setSessionActive] = useState(false);

  const titleId = useId();
  const keyId = useId();
  const codeId = useId();
  const codeHintId = useId();
  const dialogRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  // Reset the form each time the dialog opens, and learn whether a session exists.
  useEffect(() => {
    if (!isOpen) return;
    setApiKey('');
    setTotpCode('');
    setShowKey(false);
    setStatus('IDLE');
    setMessage('');
    let cancelled = false;
    checkSession().then(result => {
      if (!cancelled) setSessionActive(result.authenticated);
    });
    return () => {
      cancelled = true;
    };
  }, [isOpen]);

  // Focus the key field on open, close on Escape, keep Tab inside the dialog,
  // and give focus back to whatever opened the dialog.
  useEffect(() => {
    if (!isOpen) return;
    const opener = document.activeElement as HTMLElement | null;
    inputRef.current?.focus();

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
        return;
      }
      if (e.key !== 'Tab' || !dialogRef.current) return;
      const focusable = dialogRef.current.querySelectorAll<HTMLElement>(
        'button:not([disabled]), input:not([disabled]), summary, [href], [tabindex]:not([tabindex="-1"])'
      );
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };

    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      opener?.focus?.();
    };
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  const busy = status === 'WORKING';

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    if (!apiKey.trim()) {
      setStatus('INVALID');
      setMessage('Paste the operator key first.');
      inputRef.current?.focus();
      return;
    }
    setStatus('WORKING');
    setMessage('Signing in…');
    try {
      await loginWithKey(apiKey.trim(), totpCode.trim() || undefined);
      setSessionActive(true);
      setStatus('VALID');
      setMessage('Signed in.');
      window.setTimeout(() => {
        if (onSaved) onSaved(true);
        onClose();
      }, 600);
    } catch (err) {
      setStatus('INVALID');
      setMessage(describeError(err));
    }
  };

  const handleLogout = async () => {
    setStatus('WORKING');
    setMessage('Signing out…');
    try {
      await logout();
    } catch (err) {
      setStatus('INVALID');
      setMessage(
        isTimeout(err)
          ? "The backend didn't answer in time, so you may still be signed in. Try again."
          : `You are still signed in. ${describeError(err)}`
      );
      return;
    }
    setSessionActive(false);
    setStatus('IDLE');
    setMessage('');
    if (onSaved) onSaved(false);
    onClose();
  };

  const tone =
    status === 'VALID' ? 'tone-ok' : status === 'WORKING' ? 'tone-info' : 'tone-critical';

  return (
    <div className="noc-modal-backdrop" onClick={onClose}>
      <div
        ref={dialogRef}
        className="noc-modal-content"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onClick={e => e.stopPropagation()}
        style={{ maxWidth: '440px' }}
      >
        <form className="noc-auth-form" onSubmit={handleSubmit} noValidate>
          <div className="noc-modal-header">
            <div className="noc-modal-title-group">
              <Key size={18} style={{ color: 'var(--accent-cyan)' }} aria-hidden="true" />
              <h2 className="noc-modal-title" id={titleId}>
                {sessionActive ? 'Signed in' : 'Sign in'}
              </h2>
            </div>
            <button type="button" className="noc-modal-close" onClick={onClose} aria-label="Close">
              <X size={16} aria-hidden="true" />
            </button>
          </div>

          <div className="noc-modal-body">
            {sessionActive ? (
              <div className="noc-notice tone-ok">
                <Check size={14} aria-hidden="true" />
                <span>This browser has an operator session. Sign in again only to replace it.</span>
              </div>
            ) : (
              <p className="noc-auth-lead">
                Paste the operator key from <code>NETWATCH_API_KEY</code> in <code>backend/.env</code>.
              </p>
            )}

            <div className="noc-field">
              <label className="noc-field__label" htmlFor={keyId}>Operator key</label>
              <div className="noc-field__control">
                <input
                  ref={inputRef}
                  id={keyId}
                  type={showKey ? 'text' : 'password'}
                  value={apiKey}
                  onChange={e => setApiKey(e.target.value)}
                  className="devices-search-input mono has-toggle"
                  autoComplete="off"
                  spellCheck={false}
                  aria-invalid={status === 'INVALID' ? true : undefined}
                />
                <button
                  type="button"
                  className="noc-field__toggle"
                  onClick={() => setShowKey(v => !v)}
                  aria-label={showKey ? 'Hide key' : 'Show key'}
                  aria-pressed={showKey}
                >
                  {showKey ? <EyeOff size={15} aria-hidden="true" /> : <Eye size={15} aria-hidden="true" />}
                </button>
              </div>
            </div>

            <div className="noc-field">
              <label className="noc-field__label" htmlFor={codeId}>One-time code (optional)</label>
              <div className="noc-field__control">
                <input
                  id={codeId}
                  type="text"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  pattern="[0-9]*"
                  maxLength={8}
                  value={totpCode}
                  onChange={e => setTotpCode(e.target.value.replace(/\D/g, ''))}
                  className="devices-search-input mono"
                  aria-describedby={codeHintId}
                  style={{ maxWidth: '12ch' }}
                />
              </div>
              <span className="noc-field__hint" id={codeHintId}>
                Only if two-factor sign-in is turned on.
              </span>
            </div>

            <div aria-live="polite">
              {status !== 'IDLE' && (
                <div className={`noc-notice ${tone}`}>
                  {status === 'VALID' ? (
                    <Check size={14} aria-hidden="true" />
                  ) : status === 'WORKING' ? (
                    <Loader2 size={14} className="animate-spin" aria-hidden="true" />
                  ) : (
                    <AlertCircle size={14} aria-hidden="true" />
                  )}
                  <span>{message}</span>
                </div>
              )}
            </div>

            <details className="noc-auth-more">
              <summary>How sign-in works</summary>
              <p>
                The key is swapped for a signed, HttpOnly session cookie. The key itself is never
                saved in the browser or put in a URL. Rescanning the LAN and acknowledging alerts
                use this session.
              </p>
            </details>
          </div>

          <div className="noc-modal-footer" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <div>
              {sessionActive && (
                <button
                  type="button"
                  onClick={handleLogout}
                  className="noc-btn-secondary noc-btn-danger-text"
                  disabled={busy}
                >
                  <LogOut size={13} aria-hidden="true" /> Sign out
                </button>
              )}
            </div>

            <div style={{ display: 'flex', gap: '8px' }}>
              <button type="button" className="noc-btn-secondary" onClick={onClose}>
                Cancel
              </button>
              <button type="submit" className="noc-btn-primary" disabled={busy}>
                {status === 'VALID' ? 'Signed in' : busy ? 'Signing in…' : 'Sign in'}
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  );
};
