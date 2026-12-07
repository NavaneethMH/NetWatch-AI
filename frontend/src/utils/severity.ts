/**
 * The one severity scale the UI shows (see .ux-profile.md). The backend emits
 * CRITICAL, WARNING and INFO; they map onto Critical, High and Low. Medium is
 * part of the scale but nothing emits it yet.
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

/** Backend value used when filtering by a UI level; null when the backend has none. */
export const SEVERITY_BACKEND: Record<SeverityLevel, string | null> = {
  critical: 'CRITICAL',
  high: 'WARNING',
  medium: null,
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
