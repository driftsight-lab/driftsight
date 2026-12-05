import { api } from '@/lib/api';

import type { EvalLabel, Page, RoutedReason, TraceDetail, TraceListItem } from './types';

export const PAGE_SIZE = 20;

export type PeriodKey = '24h' | '7d';

export const PERIODS: { key: PeriodKey; label: string; hours: number }[] = [
  { key: '24h', label: '최근 24시간', hours: 24 },
  { key: '7d', label: '최근 7일', hours: 24 * 7 },
];

export interface TraceFilter {
  period: PeriodKey;
  label: EvalLabel | '';
  routedReason: RoutedReason | '';
  keyword: string;
  page: number;
}

export const DEFAULT_FILTER: TraceFilter = {
  period: '24h',
  label: '',
  routedReason: '',
  keyword: '',
  page: 0,
};

/** 조회 시점 기준 기간(UTC ISO 8601, api.md 0.1). */
function rangeOf(period: PeriodKey, now: Date = new Date()) {
  const hours = PERIODS.find((p) => p.key === period)?.hours ?? 24;
  return {
    from: new Date(now.getTime() - hours * 3_600_000).toISOString(),
    to: now.toISOString(),
  };
}

/** 트레이스 목록 — api.md 3.2. 검색어는 2자 이상일 때만 보낸다. */
export function fetchTraces(filter: TraceFilter) {
  const keyword = filter.keyword.trim();
  return api.get<Page<TraceListItem>>('/traces', {
    ...rangeOf(filter.period),
    label: filter.label,
    routedReason: filter.routedReason,
    keyword: keyword.length >= 2 ? keyword : '',
    page: filter.page,
    size: PAGE_SIZE,
    sort: 'startedAt,desc',
  });
}

/** 트레이스 상세 — api.md 3.3. */
export function fetchTrace(traceId: string) {
  return api.get<TraceDetail>(`/traces/${encodeURIComponent(traceId)}`);
}
