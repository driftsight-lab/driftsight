import type { Verdict } from './types';

/** 계산할 수 없는 비율(null, api.md 8.2)은 '—'로 표시한다. */
export function percent(value: number | null): string {
  return value === null ? '—' : `${Math.round(value * 100)}%`;
}

// Landis & Koch(1977)의 kappa 해석 구간
export function kappaLabel(kappa: number | null): string {
  if (kappa === null) return '계산 불가';
  if (kappa < 0) return '우연보다 낮음';
  if (kappa <= 0.2) return '매우 약한 일치';
  if (kappa <= 0.4) return '약한 일치';
  if (kappa <= 0.6) return '보통 일치';
  if (kappa <= 0.8) return '상당한 일치';
  return '거의 완전한 일치';
}

export const VERDICT_LABEL: Record<Verdict, string> = {
  A: 'A 승',
  B: 'B 승',
  tie: '무승부',
};
