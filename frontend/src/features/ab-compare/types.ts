// docs/specs/api.md > 4.2 버전 목록 조회 · 4.4 버전 비교

export type { Page } from '@/features/traces/types';

/** 4.4가 받는 버전 종류 — 트레이스에 연결되는 3종만(4.4 비고). */
export type CompareKind = 'prompt' | 'model' | 'retrieval';

/** 4.2 응답 원소. `config`는 2KB를 넘으면 잘린 문자열이다. */
export interface VersionItem {
  versionId: number;
  kind: string;
  name: string;
  contentHash: string;
  gitCommit: string | null;
  createdAt: string;
  config: Record<string, unknown> | string;
  configTruncated: boolean;
}

/** 4.4 응답의 `a`·`b` 한쪽. 표본이 없으면 평균·비용·지연은 `null`이다. */
export interface CompareSide {
  versionName: string;
  sampleCount: number;
  meanScore: number | null;
  stdScore: number | null;
  scoreHistogram: number[];
  hallucinationRate: number | null;
  avgCostUsd: number | null;
  p95LatencyMs: number | null;
}

/** 품질 점수에 대한 검정 결과. 한쪽이라도 30건 미만이면 `pValue: null`. */
export interface Significance {
  testName: string;
  pValue: number | null;
  isSignificant: boolean;
  note: string;
}

export interface VersionCompare {
  a: CompareSide;
  b: CompareSide;
  significance: Significance;
}
