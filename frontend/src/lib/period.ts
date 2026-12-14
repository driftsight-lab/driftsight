/** 조회 기간 공통 정의 — 대시보드·트레이스·인시던트 화면이 같은 선택지와 계산을 쓴다. */

export type PeriodKey = '24h' | '7d' | '30d';

// 가장 긴 기간도 API 조회 상한(90일, api.md 0.5 INVALID_TIME_RANGE) 안에 둔다.
export const PERIODS: { key: PeriodKey; label: string; hours: number }[] = [
  { key: '24h', label: '최근 24시간', hours: 24 },
  { key: '7d', label: '최근 7일', hours: 24 * 7 },
  { key: '30d', label: '최근 30일', hours: 24 * 30 },
];

/** 세 화면의 첫 조회 기간. 수집이 멈춘 DB 사본(공개 주소)에서도 첫 화면이 비지 않게 30일로 둔다. */
export const DEFAULT_PERIOD: PeriodKey = '30d';

export interface TimeRange {
  from: string;
  to: string;
}

/** 호출 시점 기준 기간. 부를 때마다 다시 계산해 창이 앞으로 밀린다. 시각은 UTC ISO 8601(api.md 0.1). */
export function rangeOf(period: PeriodKey, now: Date = new Date()): TimeRange {
  const hours = PERIODS.find((p) => p.key === period)?.hours ?? 24;
  return {
    from: new Date(now.getTime() - hours * 3_600_000).toISOString(),
    to: now.toISOString(),
  };
}
