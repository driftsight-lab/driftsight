import type { EvalLabel, RoutedReason } from './types';

/** 라벨·라우팅 사유 표시 문구와 색 — api.md 0.6 상태값. */
export const LABEL_TEXT: Record<EvalLabel, string> = {
  SUPPORTED: '정상',
  HALLUCINATED: '환각 의심',
  UNVERIFIABLE: '판단 불가',
};

export const LABEL_CLASS: Record<EvalLabel, string> = {
  SUPPORTED: 'bg-emerald-100 text-emerald-700',
  HALLUCINATED: 'bg-red-100 text-red-700',
  UNVERIFIABLE: 'bg-amber-100 text-amber-700',
};

export const ROUTED_TEXT: Record<RoutedReason, string> = {
  threshold: '임계값 초과로 2단계 전달',
  sample: '무작위 표본으로 2단계 전달',
  none: '2단계 미전달',
};

export function LabelBadge({ label }: { label: EvalLabel | null }) {
  if (!label) {
    return (
      <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-500">검사 전</span>
    );
  }
  return (
    <span className={`rounded-full px-2 py-0.5 text-xs font-semibold ${LABEL_CLASS[label]}`}>
      {LABEL_TEXT[label]}
    </span>
  );
}
