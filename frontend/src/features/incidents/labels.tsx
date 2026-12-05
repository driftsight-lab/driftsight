import type { FallbackReason, IncidentStatus } from './types';

const STATUS: Record<IncidentStatus, { text: string; className: string }> = {
  OPEN: { text: '열림', className: 'bg-red-100 text-red-700' },
  INVESTIGATING: { text: '조사 중', className: 'bg-amber-100 text-amber-800' },
  RESOLVED: { text: '종료', className: 'bg-slate-100 text-slate-600' },
  DISMISSED: { text: '오탐', className: 'bg-slate-100 text-slate-500' },
};

/** 인시던트 상태 배지 — api.md 0.6 상태값. */
export function StatusBadge({ status }: { status: IncidentStatus }) {
  const s = STATUS[status];
  return (
    <span className={`whitespace-nowrap rounded-full px-2 py-0.5 text-xs ${s.className}`}>
      {s.text}
    </span>
  );
}

export const STATUS_OPTIONS: { value: IncidentStatus | ''; label: string }[] = [
  { value: '', label: '전체 상태' },
  { value: 'OPEN', label: STATUS.OPEN.text },
  { value: 'INVESTIGATING', label: STATUS.INVESTIGATING.text },
  { value: 'RESOLVED', label: STATUS.RESOLVED.text },
  { value: 'DISMISSED', label: STATUS.DISMISSED.text },
];

/** 규칙 기반 결과로 대체된 사유 — erd.md `incidents` 비고 `fallback_reason`. */
export const FALLBACK_LABEL: Record<FallbackReason, string> = {
  max_calls: '도구 호출 상한 도달',
  max_tokens: '토큰 상한 도달',
  budget: 'LLM 지출 한도 도달',
  invalid_conclusion: '결론 형식 검증 실패',
  llm_error: 'LLM 호출 실패',
  agent_unavailable: '에이전트 응답 없음',
  timeout: '조사 시간 초과',
};

export function isOpen(status: IncidentStatus): boolean {
  return status === 'OPEN' || status === 'INVESTIGATING';
}
