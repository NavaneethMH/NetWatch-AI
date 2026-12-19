import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Clock, DatabaseZap, KeyRound, RefreshCw, ServerCrash } from 'lucide-react';
import type { ConnectionIssue, ConnectionState } from '../../types/telemetry';

interface ConnectionBannerProps {
  connState: ConnectionState;
  connIssue: ConnectionIssue;
  storageOk: boolean;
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
  storageOk,
  nextRetryAt,
  lastMessageTime,
  onSignIn,
  onRetry,
}) => {
  // A retry does not end the problem, so the explanation stays until data arrives.
  const isRetrying = connState === 'CONNECTING' && (connIssue === 'unreachable' || connIssue === 'stalled');
  const streamDown = connState === 'OFFLINE' || connState === 'DELAYED' || isRetrying;
  // Known only from the last sample, so it says nothing once the backend is out of reach.
  const storageFailing = !storageOk && connIssue !== 'auth' && connIssue !== 'unreachable' && connState !== 'CONNECTING';
  const visible = streamDown || storageFailing;
  const bannerRef = useRef<HTMLDivElement>(null);

  // The banner sticks below the header, so the sidebar has to start below the banner.
  useLayoutEffect(() => {
    const banner = bannerRef.current;
    if (!banner || typeof ResizeObserver === 'undefined') return;
    const root = document.documentElement;
    const observer = new ResizeObserver(() => root.style.setProperty('--banner-height', `${banner.offsetHeight}px`));
    observer.observe(banner);
    return () => {
      observer.disconnect();
      root.style.removeProperty('--banner-height');
    };
  }, [visible]);
  const [now, setNow] = useState(() => Date.now());

  // Tick once a second only while there is a countdown or an age to show.
  useEffect(() => {
    if (!streamDown) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [streamDown]);

  if (!visible) return null;

  const secondsSinceUpdate = lastMessageTime ? Math.max(0, Math.round((now - lastMessageTime) / 1000)) : null;

  let tone = 'tone-critical';
  let icon = <ServerCrash size={16} />;
  let title: string;
  let detail: React.ReactNode;
  let actionLabel = 'Retry now';
  let onAction: (() => void) | null = onRetry;

  // Counters change every second, so screen readers get only the fixed text.
  const age = (text: string) => <span aria-hidden="true">{text}</span>;

  const storageDetail = "History and alerts are paused because the backend can't write to its database. Check its free disk space and log.";

  if (storageFailing && !streamDown) {
    tone = 'tone-warning';
    icon = <DatabaseZap size={16} />;
    title = "New readings aren't being saved.";
    detail = storageDetail;
    onAction = null;
  } else if (connState === 'DELAYED') {
    tone = 'tone-warning';
    icon = <Clock size={16} />;
    title = 'Live data is delayed.';
    detail = secondsSinceUpdate !== null ? age(`Last update ${secondsSinceUpdate}s ago.`) : 'Waiting for the next update.';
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
    detail = secondsSinceUpdate !== null ? age(`No update for ${secondsSinceUpdate}s.`) : 'No updates are arriving.';
    actionLabel = 'Reconnect';
  }

  return (
    <div ref={bannerRef} className={`noc-conn-banner ${tone}`} role="status" aria-live="polite">
      <span className="noc-conn-banner__icon" aria-hidden="true">{icon}</span>
      <div className="noc-conn-banner__text">
        <span className="noc-conn-banner__title">{title}</span>
        <span className="noc-conn-banner__detail">
          {detail}
          {storageFailing && streamDown && <> {storageDetail}</>}
        </span>
      </div>
      {onAction && (
        <button type="button" className="noc-conn-banner__action" onClick={onAction}>
          {connIssue === 'auth' && connState === 'OFFLINE' ? <KeyRound size={13} aria-hidden="true" /> : <RefreshCw size={13} aria-hidden="true" />}
          {actionLabel}
        </button>
      )}
    </div>
  );
};
