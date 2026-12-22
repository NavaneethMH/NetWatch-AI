/**
 * Formatting and conversion utility helpers for NetWatch NOC
 */

export function formatBytes(bytes: number, decimals = 2): string {
  if (!bytes || bytes === 0) return '0 B';
  const k = 1024;
  const dm = decimals < 0 ? 0 : decimals;
  const sizes = ['B', 'KB', 'MB', 'GB', 'TB'];
  const i = Math.floor(Math.log(bytes) / Math.log(k));
  return parseFloat((bytes / Math.pow(k, i)).toFixed(dm)) + ' ' + sizes[i];
}

export function formatUptime(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || isNaN(seconds)) return '—';
  const days = Math.floor(seconds / (3600 * 24));
  const hours = Math.floor((seconds % (3600 * 24)) / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const secs = Math.floor(seconds % 60);
  const parts = [];
  if (days > 0) parts.push(`${days}d`);
  if (hours > 0 || days > 0) parts.push(`${hours}h`);
  parts.push(`${minutes}m`);
  parts.push(`${secs}s`);
  return parts.join(' ');
}

const isNum = (v: number | null | undefined): v is number => typeof v === 'number' && Number.isFinite(v);

/** A rate in Mbps as [number, unit], scaled to kbps / Mbps / Gbps with about three significant digits. */
export function rateParts(mbps: number | null | undefined): [string, string] {
  if (!isNum(mbps)) return ['—', ''];
  const abs = Math.abs(mbps);
  if (abs === 0) return ['0', 'Mbps'];
  if (abs < 1) {
    const kbps = mbps * 1000;
    return [Math.abs(kbps) < 10 ? kbps.toFixed(1) : kbps.toFixed(0), 'kbps'];
  }
  if (abs < 1000) return [abs < 10 ? mbps.toFixed(2) : abs < 100 ? mbps.toFixed(1) : mbps.toFixed(0), 'Mbps'];
  return [(mbps / 1000).toFixed(2), 'Gbps'];
}

export function formatRate(mbps: number | null | undefined): string {
  const [value, unit] = rateParts(mbps);
  return unit ? `${value} ${unit}` : value;
}

const sameDay = (a: Date, b: Date) => a.toDateString() === b.toDateString();

/** Local time, with the date in front when it is not today. */
export function formatWhen(epochSeconds: number | null | undefined, withSeconds = false): string {
  if (!isNum(epochSeconds) || epochSeconds <= 0) return '—';
  const d = new Date(epochSeconds * 1000);
  const time = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', ...(withSeconds ? { second: '2-digit' } : {}) });
  return sameDay(d, new Date()) ? time : `${d.toLocaleDateString([], { day: 'numeric', month: 'short' })}, ${time}`;
}

/** Chart tick for a time axis; the day is added when the range spans more than a day. */
export function axisTime(epochSeconds: number, spanSeconds: number): string {
  const d = new Date(epochSeconds * 1000);
  const time = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  return spanSeconds > 86_400 ? `${d.toLocaleDateString([], { day: 'numeric', month: 'short' })} ${time}` : time;
}

export function formatTimestamp(ts: number): string {
  if (!ts) return '—';
  const d = new Date(ts * 1000);
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

export function formatIsoTime(iso: string): string {
  if (!iso) return '—';
  try {
    const d = new Date(iso);
    return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  } catch {
    return iso;
  }
}
