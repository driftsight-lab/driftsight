import type { HighlightSpan } from './types';

export interface Segment {
  text: string;
  highlighted: boolean;
}

/**
 * 응답 원문을 하이라이트 구간과 나머지로 나눈다.
 *
 * - 오프셋은 `answer` 원문 기준이다. 원문을 가공하지 않고 그대로 자른다(api.md 3.3 프론트 계약).
 * - 평가자가 여럿이면 구간이 겹칠 수 있어 정렬 후 합친다.
 * - 원문 범위를 벗어난 구간은 잘라내고, 길이가 0 이하인 구간은 버린다.
 */
export function splitByHighlights(answer: string, spans: HighlightSpan[]): Segment[] {
  const ranges = spans
    .map(({ start, end }) => [Math.max(0, start), Math.min(answer.length, end)] as const)
    .filter(([start, end]) => end > start)
    .sort((a, b) => a[0] - b[0]);

  const merged: [number, number][] = [];
  for (const [start, end] of ranges) {
    const last = merged[merged.length - 1];
    if (last && start <= last[1]) last[1] = Math.max(last[1], end);
    else merged.push([start, end]);
  }

  const segments: Segment[] = [];
  let cursor = 0;
  for (const [start, end] of merged) {
    if (start > cursor) segments.push({ text: answer.slice(cursor, start), highlighted: false });
    segments.push({ text: answer.slice(start, end), highlighted: true });
    cursor = end;
  }
  if (cursor < answer.length) segments.push({ text: answer.slice(cursor), highlighted: false });
  return segments;
}
