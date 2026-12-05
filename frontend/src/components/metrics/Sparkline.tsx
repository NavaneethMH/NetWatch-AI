import React, { useEffect, useRef, useState } from 'react';

interface SparklineProps {
  values: Array<number | null | undefined>;
  color?: string;
  /** Lower bound for the y axis, e.g. 0 for rates; omit to fit the data. */
  min?: number;
  /** Upper bound for the y axis, e.g. 100 for percentages; omit to fit the data. */
  max?: number;
}

const WIDTH = 100;
const HEIGHT = 26;

/** A tiny trend line for the last minute of a metric. Decorative only. */
export const Sparkline: React.FC<SparklineProps> = ({ values, color, min, max }) => {
  const points = values.filter((v): v is number => typeof v === 'number' && Number.isFinite(v));
  const style = color ? ({ '--spark-color': color } as React.CSSProperties) : undefined;

  if (points.length < 2) {
    return <svg className="noc-spark" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} preserveAspectRatio="none" aria-hidden="true" style={style} />;
  }

  const lo = min ?? Math.min(...points);
  let hi = max ?? Math.max(...points);
  if (hi - lo < 1e-6) hi = lo + 1;

  const step = WIDTH / (points.length - 1);
  const coords = points.map((v, i) => {
    const clamped = Math.min(hi, Math.max(lo, v));
    const y = HEIGHT - 2 - ((clamped - lo) / (hi - lo)) * (HEIGHT - 4);
    return [i * step, y] as const;
  });
  const line = coords.map(([x, y]) => `${x.toFixed(2)},${y.toFixed(2)}`).join(' ');
  const area = `0,${HEIGHT} ${line} ${WIDTH},${HEIGHT}`;
  const [lastX, lastY] = coords[coords.length - 1];

  return (
    <svg className="noc-spark" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} preserveAspectRatio="none" aria-hidden="true" style={style}>
      <polygon className="noc-spark__area" points={area} />
      <polyline className="noc-spark__line" points={line} />
      <circle className="noc-spark__dot" cx={lastX} cy={lastY} r={1.8} />
    </svg>
  );
};

/**
 * Re-renders its children with a short highlight when `value` moves by more
 * than `threshold` (relative) and at least `minDelta` (absolute), so only
 * real jumps draw the eye — not normal jitter.
 */
export const LiveValue: React.FC<{
  value: number | null | undefined;
  threshold?: number;
  minDelta?: number;
  className?: string;
  children: React.ReactNode;
}> = ({ value, threshold = 0.25, minDelta = 0, className = '', children }) => {
  const previous = useRef<number | null>(null);
  const [pulse, setPulse] = useState(0);

  useEffect(() => {
    if (typeof value !== 'number' || !Number.isFinite(value)) return;
    const prev = previous.current;
    previous.current = value;
    if (prev === null) return;
    const delta = Math.abs(value - prev);
    const base = Math.max(Math.abs(prev), 1e-6);
    if (delta >= minDelta && delta / base >= threshold) {
      setPulse(p => p + 1);
    }
  }, [value, threshold, minDelta]);

  return (
    <span key={pulse} className={`${className}${pulse > 0 ? ' noc-value-jump' : ''}`}>
      {children}
    </span>
  );
};

export const Skeleton: React.FC<{ width?: string }> = ({ width }) => (
  <span
    className="noc-skeleton"
    style={width ? ({ '--skeleton-w': width } as React.CSSProperties) : undefined}
    aria-hidden="true"
  />
);
