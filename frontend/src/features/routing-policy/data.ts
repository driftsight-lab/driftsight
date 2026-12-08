import { api } from '@/lib/api';

import type { RoutingPolicy, RoutingPolicyInput, RoutingSimulation, SimulationCell } from './types';

/** 시뮬레이션 조회 기간(일). 비용은 이 기간 합계라 하루치로 나눠 보여 준다. */
export const SIM_DAYS = 7;

const BASE_THRESHOLDS = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9];
const BASE_SAMPLE_RATES = [0, 0.05, 0.1, 0.2, 0.3];

/** 기본 격자에 현재 값을 더해 정렬한다. 축마다 최대 10개(api.md 6.2). */
function axisWith(base: number[], current: number): number[] {
  const values = new Map<string, number>();
  for (const v of [...base, current]) values.set(v.toFixed(6), v);
  return [...values.values()].sort((a, b) => a - b);
}

export interface SimulationAxes {
  thresholds: number[];
  sampleRates: number[];
}

/** 현재 정책이 격자 위에 오도록 `τ`·`r` 축을 만든다. */
export function axesFor(policy: RoutingPolicy): SimulationAxes {
  return {
    thresholds: axisWith(BASE_THRESHOLDS, policy.threshold),
    sampleRates: axisWith(BASE_SAMPLE_RATES, policy.sampleRate),
  };
}

export function sameValue(a: number, b: number): boolean {
  return Math.abs(a - b) < 1e-9;
}

export function findCell(
  grid: SimulationCell[],
  threshold: number,
  sampleRate: number,
): SimulationCell | null {
  return (
    grid.find((c) => sameValue(c.threshold, threshold) && sameValue(c.sampleRate, sampleRate)) ??
    null
  );
}

/** 기간 합계 비용 → 하루 평균. */
export function perDay(costUsd: number | null): number | null {
  return costUsd === null ? null : costUsd / SIM_DAYS;
}

export function fetchPolicy(): Promise<RoutingPolicy> {
  return api.get<RoutingPolicy>('/routing-policy');
}

/** 호출 시점 기준 최근 `SIM_DAYS`일, 시각은 UTC ISO 8601(api.md 0.1). */
export function fetchSimulation(axes: SimulationAxes): Promise<RoutingSimulation> {
  const now = new Date();
  return api.get<RoutingSimulation>('/routing-policy/simulation', {
    from: new Date(now.getTime() - SIM_DAYS * 86_400_000).toISOString(),
    to: now.toISOString(),
    thresholds: axes.thresholds.join(','),
    sampleRates: axes.sampleRates.join(','),
  });
}

export function applyPolicy(input: RoutingPolicyInput): Promise<RoutingPolicy> {
  return api.put<RoutingPolicy>('/routing-policy', input);
}
