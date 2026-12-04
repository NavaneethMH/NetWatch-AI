import React, { useState, useEffect } from 'react';
import { Key, Shield, Check, X, Eye, EyeOff, AlertCircle } from 'lucide-react';
import { getOperatorKey, setOperatorKey } from '../../utils/auth';
import { apiUrl } from '../../utils/api';

interface AuthModalProps {
  isOpen: boolean;
  onClose: () => void;
  onSaved?: () => void;
}

export const AuthModal: React.FC<AuthModalProps> = ({ isOpen, onClose, onSaved }) => {
  const [apiKey, setApiKey] = useState('');
  const [showKey, setShowKey] = useState(false);
  const [savedSuccess, setSavedSuccess] = useState(false);
  const [testStatus, setTestStatus] = useState<'IDLE' | 'TESTING' | 'VALID' | 'INVALID'>('IDLE');
  const [testMessage, setTestMessage] = useState('');

  useEffect(() => {
    if (isOpen) {
      setApiKey(getOperatorKey() || '');
      setSavedSuccess(false);
      setTestStatus('IDLE');
      setTestMessage('');
    }
  }, [isOpen]);

  if (!isOpen) return null;

  const handleSave = () => {
    setOperatorKey(apiKey.trim());
    setSavedSuccess(true);
    setTimeout(() => {
      setSavedSuccess(false);
      if (onSaved) onSaved();
      onClose();
    }, 800);
  };

  const handleClear = () => {
    setApiKey('');
    setOperatorKey('');
    setTestStatus('IDLE');
    setTestMessage('');
    // Force the live stream to drop and re-render header state without the key.
    if (onSaved) onSaved();
    onClose();
  };

  const testKey = async () => {
    if (!apiKey.trim()) {
      setTestStatus('INVALID');
      setTestMessage('Please enter a key to test.');
      return;
    }
    setTestStatus('TESTING');
    try {
      // Use a non-mutating read endpoint so testing a key has no side effects.
      const res = await fetch(apiUrl('/api/system/current'), {
        method: 'GET',
        headers: { 'X-NetWatch-Key': apiKey.trim() }
      });
      if (res.status === 200) {
        setTestStatus('VALID');
        setTestMessage('Key validated successfully!');
      } else if (res.status === 401 || res.status === 403) {
        setTestStatus('INVALID');
        setTestMessage(
          res.status === 403
            ? 'Access denied: the server may not have NETWATCH_API_KEY configured.'
            : 'Authentication failed: invalid operator key.'
        );
      } else if (res.status === 429) {
        setTestStatus('VALID');
        setTestMessage('Key accepted, but the server is rate limiting requests.');
      } else {
        setTestStatus('INVALID');
        setTestMessage(`Unexpected server response: HTTP ${res.status}.`);
      }
    } catch {
      setTestStatus('INVALID');
      setTestMessage('Could not connect to backend server.');
    }
  };

  return (
    <div className="noc-modal-backdrop" onClick={onClose}>
      <div className="noc-modal-content" onClick={e => e.stopPropagation()} style={{ maxWidth: '480px' }}>
        <div className="noc-modal-header">
          <div className="noc-modal-title-group">
            <Key size={18} style={{ color: 'var(--accent-cyan)' }} />
            <h3 className="noc-modal-title">Operator Authentication Key</h3>
          </div>
          <button className="noc-modal-close" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="noc-modal-body">
          <p className="noc-modal-message">
            Supply the <strong style={{ color: 'var(--accent-cyan)' }}>NETWATCH_API_KEY</strong> configured on your server.
            Privileged operations like manual LAN rescans and alert acknowledgments require this key.
            Credentials are kept in <strong style={{ color: 'var(--text-main)' }}>sessionStorage</strong> only and never leaked into static bundles.
          </p>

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

          {testStatus !== 'IDLE' && (
            <div style={{
              display: 'flex',
              alignItems: 'center',
              gap: '8px',
              fontSize: '12px',
              padding: '8px 12px',
              borderRadius: '4px',
              background: testStatus === 'VALID' ? 'rgba(16, 185, 129, 0.12)' : testStatus === 'TESTING' ? 'rgba(0, 212, 255, 0.1)' : 'rgba(239, 68, 68, 0.12)',
              color: testStatus === 'VALID' ? '#10b981' : testStatus === 'TESTING' ? 'var(--accent-cyan)' : '#ef4444',
              border: `1px solid ${testStatus === 'VALID' ? 'rgba(16, 185, 129, 0.3)' : testStatus === 'TESTING' ? 'rgba(0, 212, 255, 0.3)' : 'rgba(239, 68, 68, 0.3)'}`
            }}>
              {testStatus === 'VALID' ? <Check size={14} /> : testStatus === 'TESTING' ? <Shield size={14} /> : <AlertCircle size={14} />}
              <span>{testMessage}</span>
            </div>
          )}
        </div>

        <div className="noc-modal-footer" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <div style={{ display: 'flex', gap: '8px' }}>
            <button
              type="button"
              onClick={testKey}
              className="noc-btn-secondary"
              disabled={testStatus === 'TESTING' || !apiKey.trim()}
            >
              Test Key
            </button>
            {apiKey && (
              <button
                type="button"
                onClick={handleClear}
                className="noc-btn-secondary"
                style={{ color: 'var(--status-critical)' }}
              >
                Clear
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
              onClick={handleSave}
            >
              {savedSuccess ? <Check size={14} /> : <Shield size={14} />}
              <span>{savedSuccess ? 'Saved' : 'Save Session Key'}</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
