import React, { useState } from 'react';
import { Copy } from 'lucide-react';

interface StateMessageProps {
  icon?: React.ElementType;
  /** Tone colour for the icon. */
  tone?: 'ok' | 'info' | 'warning' | 'critical' | 'muted';
  title: string;
  body?: React.ReactNode;
  actions?: React.ReactNode;
  /** Technical detail for support; offered behind a "Copy error details" button. */
  details?: string;
}

const TONE_COLOR: Record<NonNullable<StateMessageProps['tone']>, string> = {
  ok: 'var(--status-ok)',
  info: 'var(--status-info)',
  warning: 'var(--status-warning)',
  critical: 'var(--status-critical)',
  muted: 'var(--text-dim)',
};

/** Empty, no-results and error states: what happened, why, and the next step. */
export const StateMessage: React.FC<StateMessageProps> = ({ icon: Icon, tone = 'muted', title, body, actions, details }) => {
  const [copied, setCopied] = useState(false);
  const copy = () => {
    if (!details) return;
    navigator.clipboard?.writeText(details).then(() => setCopied(true), () => setCopied(false));
  };

  return (
    <div className="noc-state" role={tone === 'critical' ? 'alert' : undefined}>
      {Icon && <Icon size={24} style={{ color: TONE_COLOR[tone] }} aria-hidden="true" />}
      <p className="noc-state__title">{title}</p>
      {body && <p className="noc-state__body">{body}</p>}
      {(actions || details) && (
        <div className="noc-state__actions">
          {actions}
          {details && (
            <button type="button" className="noc-btn-secondary" onClick={copy}>
              <Copy size={14} aria-hidden="true" />
              {copied ? 'Copied' : 'Copy error details'}
            </button>
          )}
        </div>
      )}
    </div>
  );
};
