/** 표시 형식 공통 함수. 값이 없으면 `–`로 보여 준다(0으로 채우지 않는다, api.md 2.2). */

const EMPTY = '–';

export function score(value: number | null | undefined, digits = 2): string {
  return value === null || value === undefined ? EMPTY : value.toFixed(digits);
}

export function percent(value: number | null | undefined, digits = 1): string {
  return value === null || value === undefined ? EMPTY : `${(value * 100).toFixed(digits)}%`;
}

export function usd(value: number | null | undefined): string {
  if (value === null || value === undefined) return EMPTY;
  return value !== 0 && Math.abs(value) < 0.01 ? `$${value.toFixed(4)}` : `$${value.toFixed(2)}`;
}

export function latency(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return EMPTY;
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms)} ms`;
}

/** UTC ISO 시각을 브라우저 지역 시간으로 표시한다(api.md 0.1 — 표시 변환은 프론트). */
export function dateTime(iso: string): string {
  return new Date(iso).toLocaleString('ko-KR', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}
