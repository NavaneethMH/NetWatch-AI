import React from 'react';
import {
  Activity,
  Wifi,
  WifiOff,
  RefreshCw,
  Database,
  Radio,
  Key,
  Menu,
  X
} from 'lucide-react';
import { Tooltip } from '../ui/Tooltip';
import type { ConnectionState } from '../../types/telemetry';

interface HeaderProps {
  connState: ConnectionState;
  /** The stream was refused for lack of a session: the backend is up, access is not. */
  signedOut: boolean;
  storageOk: boolean;
  /** Null when unknown; the badge is hidden rather than guessed. */
  activeInterface: string | null;
  lastSyncFormatted: string;
  hasSession: boolean;
  navOpen: boolean;
  navId: string;
  onToggleNav: () => void;
  onOpenAuth: () => void;
  onReconnect: () => void;
}

export const Header: React.FC<HeaderProps> = ({
  connState,
  signedOut,
  storageOk,
  activeInterface,
  lastSyncFormatted,
  hasSession,
  navOpen,
  navId,
  onToggleNav,
  onOpenAuth,
  onReconnect,
}) => {
  return (
    <header className="noc-header">
      <div className="noc-header-brand">
        <button
          type="button"
          className="noc-btn-icon noc-menu-btn"
          onClick={onToggleNav}
          aria-expanded={navOpen}
          aria-controls={navId}
          aria-label={navOpen ? 'Close navigation' : 'Open navigation'}
        >
          {navOpen ? <X size={15} aria-hidden="true" /> : <Menu size={15} aria-hidden="true" />}
        </button>
        <div className="noc-logo-badge" aria-hidden="true">
          <Activity size={16} strokeWidth={2.6} />
        </div>
        <div className="noc-brand-text">
          <span className="noc-brand-title">
            NETWATCH <span className="noc-brand-accent">AI</span>
          </span>
          <span className="noc-brand-subtitle">Network monitoring</span>
        </div>
      </div>

      <div className="noc-header-controls">
        {activeInterface && (
          <div className="noc-badge noc-badge-adapter" title="Primary active interface">
            <Radio size={12} color="var(--accent-cyan)" aria-hidden="true" />
            <span className="mono">{activeInterface}</span>
          </div>
        )}

        {/* The banner explains a storage failure; a green badge beside it would deny it. */}
        {storageOk && !signedOut && (
          <div className="noc-badge noc-badge-db" title="Samples are being saved to the local database">
            <Database size={12} color="var(--status-ok)" aria-hidden="true" />
            <span>Saving</span>
          </div>
        )}

        <div role="status" aria-live="polite" aria-atomic="true">
          {connState === 'LIVE' && (
            <div className="noc-badge badge-live" title="Receiving live updates">
              <span className="pulse-dot" aria-hidden="true"></span>
              <Wifi size={12} aria-hidden="true" />
              <span>Live</span>
            </div>
          )}

          {connState === 'DELAYED' && (
            <div className="noc-badge badge-warning" title="No update for more than 4.5 seconds">
              <span className="pulse-dot" style={{ backgroundColor: 'var(--status-warning)' }} aria-hidden="true"></span>
              <span>Delayed</span>
            </div>
          )}

          {connState === 'CONNECTING' && (
            <div className="noc-badge badge-info" title="Connecting to the live stream">
              <RefreshCw size={11} className="animate-spin" aria-hidden="true" />
              <span>Connecting</span>
            </div>
          )}

          {connState === 'OFFLINE' && signedOut && (
            <div className="noc-badge" title="Sign in to receive live updates">
              <Key size={12} aria-hidden="true" />
              <span>Signed out</span>
            </div>
          )}

          {connState === 'OFFLINE' && !signedOut && (
            <div className="noc-badge badge-critical" title="Not receiving live updates">
              <span className="pulse-dot" style={{ backgroundColor: 'var(--status-critical)' }} aria-hidden="true"></span>
              <WifiOff size={12} aria-hidden="true" />
              <span>Offline</span>
            </div>
          )}
        </div>

        <div className="noc-sync-info">
          <span className="noc-sync-label">Updated</span>
          <span className="mono noc-sync-val">{lastSyncFormatted}</span>
        </div>

        <Tooltip label={hasSession ? 'Manage session' : 'Sign in'}>
          <button
            type="button"
            onClick={onOpenAuth}
            className={`noc-btn-icon${hasSession ? ' is-signed-in' : ''}`}
            aria-label={hasSession ? 'Manage session (signed in)' : 'Sign in'}
            id="header-auth-btn"
          >
            <Key size={14} aria-hidden="true" />
          </button>
        </Tooltip>

        <Tooltip label="Reconnect live stream" alignEnd>
          <button
            type="button"
            onClick={onReconnect}
            className="noc-btn-icon"
            aria-label="Reconnect live stream"
          >
            <RefreshCw size={14} aria-hidden="true" />
          </button>
        </Tooltip>
      </div>
    </header>
  );
};
