import React from 'react';

interface TooltipProps {
  /** Same verb-first text as the control's aria-label. */
  label: string;
  /** Optional keyboard shortcut, e.g. "R". */
  shortcut?: string;
  /** Anchor the bubble to the trigger's right edge (for controls near the window edge). */
  alignEnd?: boolean;
  children: React.ReactNode;
}

/**
 * Tooltip for icon-only controls: shows on hover and keyboard focus. The
 * bubble is aria-hidden because the control carries the same text as its
 * aria-label.
 */
export const Tooltip: React.FC<TooltipProps> = ({ label, shortcut, alignEnd, children }) => (
  <span className={`tip${alignEnd ? ' tip--end' : ''}`}>
    {children}
    <span className="tip__bubble" aria-hidden="true">
      {label}
      {shortcut && <kbd className="tip__kbd">{shortcut}</kbd>}
    </span>
  </span>
);
