import { api } from '@/lib/api';
import type { TimeRange } from '@/lib/period';

import type {
  MetricsCost,
  MetricsSummary,
  MetricsTimeseries,
  PageInfo,
  RoutedReason,
  RoutingDistribution,
  VersionChange,
} from './types';

export const fetchSummary = (range: TimeRange) =>
  api.get<MetricsSummary>('/metrics/summary', { ...range });

export const fetchTimeseries = (range: TimeRange) =>
  api.get<MetricsTimeseries>('/metrics/timeseries', { ...range, metric: 'quality_score' });

export const fetchCost = (range: TimeRange) =>
  api.get<MetricsCost>('/metrics/cost', { ...range, groupBy: 'version' });

export const fetchVersionChanges = (range: TimeRange) =>
  api.get<VersionChange[]>('/version-changes', { ...range });

const ROUTED_REASONS: RoutedReason[] = ['threshold', 'sample', 'none'];

/**
 * 2단계 라우팅 사유별 트레이스 수(인수 기준 8.5-03).
 * 전용 집계 API가 없어 트레이스 목록(3.2)을 사유로 거르고 `totalElements`만 읽는다.
 */
export async function fetchRoutingDistribution(range: TimeRange): Promise<RoutingDistribution> {
  const counts = await Promise.all(
    ROUTED_REASONS.map((routedReason) =>
      api.get<PageInfo>('/traces', { ...range, routedReason, page: 0, size: 1 }),
    ),
  );
  return {
    threshold: counts[0].totalElements,
    sample: counts[1].totalElements,
    none: counts[2].totalElements,
  };
}
