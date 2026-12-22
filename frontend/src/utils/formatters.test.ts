import { describe, expect, it, vi } from 'vitest';
import { axisTime, formatRate, formatWhen, rateParts } from './formatters';

describe('formatRate', () => {
  it.each([
    [null, '—'],
    [0, '0 Mbps'],
    [0.0064, '6.4 kbps'],
    [0.077, '77 kbps'],
    [5.691, '5.69 Mbps'],
    [84.2, '84.2 Mbps'],
    [940, '940 Mbps'],
    [1250, '1.25 Gbps'],
  ])('shows %s as %s', (mbps, text) => {
    expect(formatRate(mbps)).toBe(text);
  });

  it('keeps the unit apart for large displays', () => {
    expect(rateParts(0.5)).toEqual(['500', 'kbps']);
    expect(rateParts(undefined)).toEqual(['—', '']);
  });
});

describe('times', () => {
  it('adds the date only for other days', () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(2026, 11, 21, 12, 0, 0));
    const today = new Date(2026, 11, 21, 9, 5).getTime() / 1000;
    const earlier = new Date(2026, 11, 18, 9, 5).getTime() / 1000;
    expect(formatWhen(today)).not.toMatch(/Dec/);
    expect(formatWhen(earlier)).toMatch(/18/);
    expect(formatWhen(0)).toBe('—');
  });

  it('puts the day on ticks of multi-day charts', () => {
    const t = new Date(2026, 11, 18, 9, 5).getTime() / 1000;
    expect(axisTime(t, 3600)).not.toMatch(/18/);
    expect(axisTime(t, 7 * 86_400)).toMatch(/18/);
  });
});
