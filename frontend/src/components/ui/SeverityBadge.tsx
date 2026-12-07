import React from 'react';
import { AlertOctagon, AlertTriangle, CircleAlert, Info } from 'lucide-react';
import { SEVERITY_LABEL, toSeverity } from '../../utils/severity';
import type { SeverityLevel } from '../../utils/severity';

const ICONS: Record<SeverityLevel, React.ElementType> = {
  critical: AlertOctagon,
  high: AlertTriangle,
  medium: CircleAlert,
  low: Info,
};

/** Severity as colour + icon + label, so it never relies on colour alone. */
export const SeverityBadge: React.FC<{ severity: string | SeverityLevel }> = ({ severity }) => {
  const level = toSeverity(severity);
  const Icon = ICONS[level];
  return (
    <span className={`sev-badge sev-${level}`}>
      <Icon size={12} aria-hidden="true" />
      {SEVERITY_LABEL[level]}
    </span>
  );
};
