import { api } from '@/lib/api';
import { DEFAULT_PERIOD, type PeriodKey, rangeOf } from '@/lib/period';

import type { EvalLabel, Page, RoutedReason, TraceDetail, TraceListItem } from './types';

export const PAGE_SIZE = 20;

export interface TraceFilter {
  period: PeriodKey;
  label: EvalLabel | '';
  routedReason: RoutedReason | '';
  keyword: string;
  page: number;
}

export const DEFAULT_FILTER: TraceFilter = {
  period: DEFAULT_PERIOD,
  label: '',
  routedReason: '',
  keyword: '',
  page: 0,
};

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
