// docs/specs/api.md > 6.1.1 현재 정책 조회 · 6.2 정책 시뮬레이션 조회 · 6.3 정책 적용

/** 6.1.1 응답. 변경 이력이 없으면 `source: 'default'`이고 이력 필드는 `null`이다. */
export interface RoutingPolicy {
  threshold: number;
  sampleRate: number;
  versionId: number | null;
  source: 'default' | 'console' | 'deploy' | 'injection';
  changedAt: string | null;
  changedBy: string | null;
}

/** 6.3 요청 바디. `note`는 보내지 않는다. */
export interface RoutingPolicyInput {
  threshold: number;
  sampleRate: number;
}

/** 6.2 `grid[]` 원소. 2단계 결과가 없으면 비용, 표본 결과가 없으면 누락률이 `null`이다. */
export interface SimulationCell {
  threshold: number;
  sampleRate: number;
  stage2Count: number;
  estimatedCostUsd: number | null;
  missRate: number | null;
  savingRate: number;
}

export interface RoutingSimulation {
  grid: SimulationCell[];
  /** 계산식의 N — 기간 안에 1단계 결과가 있는 트레이스 수 */
  traceCount: number;
  baseline: { fullJudgeCostUsd: number | null };
  note: string;
}
