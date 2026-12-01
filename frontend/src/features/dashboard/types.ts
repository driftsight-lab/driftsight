/** 대시보드 응답 타입 — api.md 2.2 · 2.3 · 2.4 · 4.3. 명세에 없는 필드는 넣지 않는다. */

export interface MetricsSummary {
  traceCount: number;
  avgQualityScore: number | null;
  hallucinationRate: number | null;
  totalCostUsd: number;
  generationCostUsd: number;
  evaluationCostUsd: number;
  p95LatencyMs: number;
  stage2Ratio: number;
}

export interface TimeseriesPoint {
  windowStart: string;
  sampleCount: number;
  value: number | null;
  isDrift: boolean;
  deferred: boolean;
}

export interface TimeseriesAnnotation {
  changedAt: string;
  changeId: number;
  kind: string;
  source: 'deploy' | 'injection' | 'console';
  label: string;
}

export interface MetricsTimeseries {
  points: TimeseriesPoint[];
  annotations: TimeseriesAnnotation[];
}

export interface CostItem {
  key: string | null;
  label: string | null;
  traceCount: number;
  generationCostUsd: number;
  evaluationCostUsd: number;
  stage2Count: number;
}

export interface MetricsCost {
  items: CostItem[];
  projectedFullJudgeCostUsd: number | null;
  savingRate: number | null;
}

export interface VersionRef {
  id: number;
  name: string;
}

export interface VersionChange {
  changeId: number;
  kind: string;
  source: 'deploy' | 'injection' | 'console';
  fromVersion: VersionRef | null;
  toVersion: VersionRef;
  gitCommit: string | null;
  actor: string | null;
  changedAt: string;
}

/** 트레이스 목록 페이징 응답 — api.md 0.4 페이징 표준. 분포 패널은 `totalElements`만 쓴다. */
export interface PageInfo {
  page: number;
  size: number;
  totalElements: number;
  hasNext: boolean;
}

export type RoutedReason = 'threshold' | 'sample' | 'none';

export type RoutingDistribution = Record<RoutedReason, number>;
