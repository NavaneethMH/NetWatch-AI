import type { AlertItemData } from '../types/telemetry';

/**
 * The one severity scale the UI shows (see .ux-profile.md). The backend emits
 * CRITICAL, WARNING, MEDIUM and INFO; they map onto Critical, High, Medium and Low.
 */
export type SeverityLevel = 'critical' | 'high' | 'medium' | 'low';

export const SEVERITY_LABEL: Record<SeverityLevel, string> = {
  critical: 'Critical',
  high: 'High',
  medium: 'Medium',
  low: 'Low',
};

/** Order for sorting, most severe first. */
export const SEVERITY_RANK: Record<SeverityLevel, number> = {
  critical: 0,
  high: 1,
  medium: 2,
  low: 3,
};

/** Backend value used when filtering by a UI level. */
export const SEVERITY_BACKEND: Record<SeverityLevel, string> = {
  critical: 'CRITICAL',
  high: 'WARNING',
  medium: 'MEDIUM',
  low: 'INFO',
};

export function toSeverity(raw: string | null | undefined): SeverityLevel {
  switch ((raw ?? '').toUpperCase()) {
    case 'CRITICAL':
      return 'critical';
    case 'WARNING':
    case 'HIGH':
      return 'high';
    case 'MEDIUM':
      return 'medium';
    default:
      return 'low';
  }
}

/** Most severe first, then the most recently seen. */
export function bySeverity(a: AlertItemData, b: AlertItemData): number {
  return SEVERITY_RANK[toSeverity(a.severity)] - SEVERITY_RANK[toSeverity(b.severity)] || b.last_seen_at - a.last_seen_at;
}
