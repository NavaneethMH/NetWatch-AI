import React, { useEffect, useState } from 'react';
import { Clock, KeyRound, RefreshCw, ServerCrash } from 'lucide-react';
import type { ConnectionIssue, ConnectionState } from '../../types/telemetry';

interface ConnectionBannerProps {
  connState: ConnectionState;
  connIssue: ConnectionIssue;
  nextRetryAt: number | null;
  lastMessageTime: number | null;
  onSignIn: () => void;
  onRetry: () => void;
}

/**
 * One clear explanation of why live data is missing, with the action that
 * fixes it. Replaces the wall of dashes the cards show on their own.
 */
export const ConnectionBanner: React.FC<ConnectionBannerProps> = ({
  connState,
  connIssue,
  nextRetryAt,
  lastMessageTime,
  onSignIn,
  onRetry,
}) => {
  const visible = connState === 'OFFLINE' || connState === 'DELAYED';
  const [now, setNow] = useState(() => Date.now());

  // Tick once a second only while there is a countdown or an age to show.
  useEffect(() => {
    if (!visible) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [visible]);

  if (!visible) return null;

  const secondsSinceUpdate = lastMessageTime ? Math.max(0, Math.round((now - lastMessageTime) / 1000)) : null;

  let tone = 'tone-critical';
  let icon = <ServerCrash size={16} />;
  let title: string;
  let detail: React.ReactNode;
  let actionLabel = 'Retry now';
  let onAction = onRetry;

  if (connState === 'DELAYED') {
    tone = 'tone-warning';
    icon = <Clock size={16} />;
    title = 'Live data is delayed.';
    detail = secondsSinceUpdate !== null ? `Last update ${secondsSinceUpdate}s ago.` : 'Waiting for the next update.';
    actionLabel = 'Reconnect';
  } else if (connIssue === 'auth') {
    tone = 'tone-info';
    icon = <KeyRound size={16} />;
    title = 'Sign in to see live data.';
    detail = (
      <>
        Use the operator key set as <code className="mono">NETWATCH_API_KEY</code> in{' '}
        <code className="mono">backend/.env</code>.
      </>
    );
    actionLabel = 'Sign in';
    onAction = onSignIn;
  } else if (connIssue === 'unreachable') {
    const retryIn = nextRetryAt ? Math.max(0, Math.ceil((nextRetryAt - now) / 1000)) : null;
    title = "Can't reach the NetWatch backend.";
    detail = (
      <>
        Check that the backend window is running.{' '}
        <span aria-hidden="true">
          {retryIn !== null && retryIn > 0 ? `Retrying in ${retryIn}s.` : 'Retrying…'}
        </span>
      </>
    );
  } else {
    title = 'The live stream stopped.';
    detail = secondsSinceUpdate !== null ? `No update for ${secondsSinceUpdate}s.` : 'No updates are arriving.';
    actionLabel = 'Reconnect';
  }

  return (
    <div className={`noc-conn-banner ${tone}`} role="status" aria-live="polite">
      <span className="noc-conn-banner__icon" aria-hidden="true">{icon}</span>
      <div className="noc-conn-banner__text">
        <span className="noc-conn-banner__title">{title}</span>
        <span className="noc-conn-banner__detail">{detail}</span>
      </div>
      <button type="button" className="noc-conn-banner__action" onClick={onAction}>
        {connIssue === 'auth' && connState === 'OFFLINE' ? <KeyRound size={13} aria-hidden="true" /> : <RefreshCw size={13} aria-hidden="true" />}
        {actionLabel}
      </button>
    </div>
  );
};
