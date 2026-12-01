import { api } from '@/lib/api';

import type { MetricsCost, MetricsSummary, MetricsTimeseries, VersionChange } from './types';

export type PeriodKey = '24h' | '7d';

export const PERIODS: { key: PeriodKey; label: string; hours: number }[] = [
  { key: '24h', label: '최근 24시간', hours: 24 },
  { key: '7d', label: '최근 7일', hours: 24 * 7 },
];

export interface TimeRange {
  from: string;
  to: string;
}

/** 호출 시점 기준 기간. 폴링마다 다시 계산해 창이 앞으로 밀린다. 시각은 UTC ISO 8601(api.md 0.1). */
export function rangeOf(period: PeriodKey, now: Date = new Date()): TimeRange {
  const hours = PERIODS.find((p) => p.key === period)?.hours ?? 24;
  return {
    from: new Date(now.getTime() - hours * 3_600_000).toISOString(),
    to: now.toISOString(),
  };
}

export const fetchSummary = (range: TimeRange) =>
  api.get<MetricsSummary>('/metrics/summary', { ...range });

export const fetchTimeseries = (range: TimeRange) =>
  api.get<MetricsTimeseries>('/metrics/timeseries', { ...range, metric: 'quality_score' });

export const fetchCost = (range: TimeRange) =>
  api.get<MetricsCost>('/metrics/cost', { ...range, groupBy: 'version' });

export const fetchVersionChanges = (range: TimeRange) =>
  api.get<VersionChange[]>('/version-changes', { ...range });
