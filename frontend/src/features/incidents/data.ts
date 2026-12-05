import { api, buildQuery } from '@/lib/api';

import type {
  DismissResult,
  IncidentDetail,
  IncidentListItem,
  IncidentStatus,
  Page,
} from './types';

export const PAGE_SIZE = 20;

export type PeriodKey = '24h' | '7d';

export const PERIODS: { key: PeriodKey; label: string; hours: number }[] = [
  { key: '24h', label: '최근 24시간', hours: 24 },
  { key: '7d', label: '최근 7일', hours: 24 * 7 },
];

export interface IncidentFilter {
  period: PeriodKey;
  status: IncidentStatus | '';
  page: number;
}

export const DEFAULT_FILTER: IncidentFilter = { period: '7d', status: '', page: 0 };

/** 조회 시점 기준 기간(UTC ISO 8601, api.md 0.1). */
export function rangeOf(period: PeriodKey, now: Date = new Date()) {
  const hours = PERIODS.find((p) => p.key === period)?.hours ?? 24;
  return {
    from: new Date(now.getTime() - hours * 3_600_000).toISOString(),
    to: now.toISOString(),
  };
}

/** 인시던트 목록 — api.md 5.2. `detectedAt` 최신순. */
export function fetchIncidents(filter: IncidentFilter, size: number = PAGE_SIZE) {
  return api.get<Page<IncidentListItem>>('/incidents', {
    ...rangeOf(filter.period),
    status: filter.status,
    page: filter.page,
    size,
  });
}

/** 열린 인시던트(조사 중 포함) — 상태를 여러 개 보내므로 쿼리 문자열을 직접 만든다. */
export function fetchOpenIncidents(range: { from: string; to: string }) {
  const query = `${buildQuery({ ...range, size: 5 })}&status=OPEN&status=INVESTIGATING`;
  return api.get<Page<IncidentListItem>>(`/incidents${query}`);
}

/** 인시던트 상세 — api.md 5.3. */
export function fetchIncident(incidentId: string) {
  return api.get<IncidentDetail>(`/incidents/${encodeURIComponent(incidentId)}`);
}

/** 오탐 종료 — api.md 5.4. 열린 인시던트만, 이미 닫혔으면 409. */
export function dismissIncident(incidentId: string, note: string) {
  return api.patch<DismissResult>(`/incidents/${encodeURIComponent(incidentId)}`, {
    status: 'DISMISSED',
    note: note.trim() || undefined,
  });
}
