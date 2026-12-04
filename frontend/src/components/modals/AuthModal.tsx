import React, { useState, useEffect } from 'react';
import { Key, Shield, Check, X, Eye, EyeOff, AlertCircle, LogOut } from 'lucide-react';
import {
  AuthError,
  checkKey,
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

export const AuthModal: React.FC<AuthModalProps> = ({ isOpen, onClose, onSaved }) => {
  const [apiKey, setApiKey] = useState('');
  const [showKey, setShowKey] = useState(false);
  const [status, setStatus] = useState<Status>('IDLE');
  const [message, setMessage] = useState('');
  const [sessionActive, setSessionActive] = useState(false);

  useEffect(() => {
    if (!isOpen) return;
    setApiKey('');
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

  if (!isOpen) return null;

  const describeError = (err: unknown): string => {
    if (err instanceof AuthError) {
      if (err.status === 401) return 'Authentication failed: invalid operator key.';
      if (err.status === 403) return 'Access denied: the server has no NETWATCH_API_KEY configured.';
      if (err.status === 429) return 'Rate limited by the server. Wait a moment and try again.';
      return err.message;
    }
    return 'Could not connect to the backend server.';
  };

  const handleLogin = async () => {
    if (!apiKey.trim()) {
      setStatus('INVALID');
      setMessage('Enter the operator key to sign in.');
      return;
    }
    setStatus('WORKING');
    setMessage('Exchanging key for a secure session...');
    try {
      await loginWithKey(apiKey);
      setSessionActive(true);
      setStatus('VALID');
      setMessage('Signed in. The key is no longer stored in the browser.');
      window.setTimeout(() => {
        if (onSaved) onSaved(true);
        onClose();
      }, 700);
    } catch (err) {
      setStatus('INVALID');
      setMessage(describeError(err));
    }
  };

  const handleTest = async () => {
    if (!apiKey.trim()) {
      setStatus('INVALID');
      setMessage('Enter a key to test.');
      return;
    }
    setStatus('WORKING');
    setMessage('Validating key...');
    try {
      await checkKey(apiKey);
      setStatus('VALID');
      setMessage('Key is valid.');
    } catch (err) {
      setStatus('INVALID');
      setMessage(describeError(err));
    }
  };

  const handleLogout = async () => {
    setStatus('WORKING');
    setMessage('Closing session...');
    await logout();
    setSessionActive(false);
    setStatus('IDLE');
    setMessage('');
    if (onSaved) onSaved(false);
    onClose();
  };

  const busy = status === 'WORKING';

  return (
    <div className="noc-modal-backdrop" onClick={onClose}>
      <div className="noc-modal-content" onClick={e => e.stopPropagation()} style={{ maxWidth: '480px' }}>
        <div className="noc-modal-header">
          <div className="noc-modal-title-group">
            <Key size={18} style={{ color: 'var(--accent-cyan)' }} />
            <h3 className="noc-modal-title">Operator Session</h3>
          </div>
          <button className="noc-modal-close" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="noc-modal-body">
          <p className="noc-modal-message">
            Sign in with the <strong style={{ color: 'var(--accent-cyan)' }}>NETWATCH_API_KEY</strong> configured
            on your server. The key is exchanged for a signed, <strong style={{ color: 'var(--text-main)' }}>HttpOnly
            session cookie</strong> — it is never written to sessionStorage, localStorage, or URLs. Privileged
            actions such as manual LAN rescans and alert acknowledgments use this session.
          </p>

          {sessionActive && (
            <div style={{
              display: 'flex',
              alignItems: 'center',
              gap: '8px',
              fontSize: '12px',
              padding: '8px 12px',
              borderRadius: '4px',
              background: 'rgba(16, 185, 129, 0.12)',
              color: '#10b981',
              border: '1px solid rgba(16, 185, 129, 0.3)'
            }}>
              <Check size={14} />
              <span>An operator session is active in this browser.</span>
            </div>
          )}

          <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
            <label style={{ fontSize: '11px', fontWeight: 600, color: 'var(--text-dim)', letterSpacing: '0.05em' }}>
              OPERATOR API KEY
            </label>
            <div style={{ position: 'relative', display: 'flex', alignItems: 'center' }}>
              <input
                type={showKey ? 'text' : 'password'}
                value={apiKey}
                onChange={e => setApiKey(e.target.value)}
                placeholder="Enter server API key..."
                className="devices-search-input mono"
                style={{ width: '100%', paddingRight: '40px', fontSize: '13px' }}
                autoFocus
                onKeyDown={e => {
                  if (e.key === 'Enter' && !busy) void handleLogin();
                }}
              />
              <button
                type="button"
                onClick={() => setShowKey(!showKey)}
                style={{
                  position: 'absolute',
                  right: '8px',
                  background: 'transparent',
                  border: 'none',
                  color: 'var(--text-muted)',
                  cursor: 'pointer'
                }}
                title={showKey ? 'Hide key' : 'Show key'}
              >
                {showKey ? <EyeOff size={15} /> : <Eye size={15} />}
              </button>
            </div>
          </div>

          {status !== 'IDLE' && (
            <div style={{
              display: 'flex',
              alignItems: 'center',
              gap: '8px',
              fontSize: '12px',
              padding: '8px 12px',
              borderRadius: '4px',
              background: status === 'VALID' ? 'rgba(16, 185, 129, 0.12)' : status === 'WORKING' ? 'rgba(0, 212, 255, 0.1)' : 'rgba(239, 68, 68, 0.12)',
              color: status === 'VALID' ? '#10b981' : status === 'WORKING' ? 'var(--accent-cyan)' : '#ef4444',
              border: `1px solid ${status === 'VALID' ? 'rgba(16, 185, 129, 0.3)' : status === 'WORKING' ? 'rgba(0, 212, 255, 0.3)' : 'rgba(239, 68, 68, 0.3)'}`
            }}>
              {status === 'VALID' ? <Check size={14} /> : status === 'WORKING' ? <Shield size={14} /> : <AlertCircle size={14} />}
              <span>{message}</span>
            </div>
          )}
        </div>

        <div className="noc-modal-footer" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <div style={{ display: 'flex', gap: '8px' }}>
            <button
              type="button"
              onClick={handleTest}
              className="noc-btn-secondary"
              disabled={busy || !apiKey.trim()}
            >
              Test Key
            </button>
            {sessionActive && (
              <button
                type="button"
                onClick={handleLogout}
                className="noc-btn-secondary"
                disabled={busy}
                style={{ color: 'var(--status-critical)' }}
              >
                <LogOut size={13} /> Sign Out
              </button>
            )}
          </div>

          <div style={{ display: 'flex', gap: '8px' }}>
            <button className="noc-btn-secondary" onClick={onClose}>
              Cancel
            </button>
            <button
              className="noc-btn-ack"
              style={{ background: '#10b981', color: '#fff', borderColor: '#059669' }}
              onClick={handleLogin}
              disabled={busy}
            >
              {status === 'VALID' ? <Check size={14} /> : <Shield size={14} />}
              <span>{status === 'VALID' ? 'Signed In' : busy ? 'Signing In...' : 'Sign In'}</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
