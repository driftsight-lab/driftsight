import { EmptyState } from '@/components/Panel';

import { FALLBACK_LABEL } from './labels';
import type { FallbackReason, InvestigationStep } from './types';

// 도구 결과의 목록 키 — api.md 11.2 도구별 반환 형식
const LIST_KEYS = ['changes', 'points', 'traces', 'evaluations'] as const;

/** 도구 결과를 한 줄로 요약한다(목록 건수·잘림 여부). */
function resultText(step: InvestigationStep): string {
  if (step.errorMessage) return `실패: ${step.errorMessage}`;
  const result = step.resultSummary;
  if (!result) return '결과 없음';
  const key = LIST_KEYS.find((k) => Array.isArray(result[k]));
  if (!key) return '결과 수신';
  const items = result[key];
  const count = Array.isArray(items) ? items.length : 0;
  return `${key} ${count}건${result.truncated === true ? ' (32KB 상한으로 잘림)' : ''}`;
}

function argsText(args: Record<string, unknown>): string {
  return Object.entries(args)
    .map(([k, v]) => `${k}=${typeof v === 'string' ? v : JSON.stringify(v)}`)
    .join(' · ');
}

/** 에이전트 조사 과정(조회 전용) — api.md 5.3 `investigation[]`, ADR-007. */
export function InvestigationSteps({
  steps,
  summary,
  fallbackReason,
  investigating,
}: {
  steps: InvestigationStep[];
  summary: string | null;
  fallbackReason: FallbackReason | null;
  investigating: boolean;
}) {
  if (steps.length === 0 && !summary) {
    return (
      <EmptyState>
        {investigating ? '에이전트가 조사 중입니다.' : '기록된 조사 과정이 없습니다.'}
      </EmptyState>
    );
  }
  return (
    <ol className="space-y-4 border-l-2 border-slate-200 pl-5">
      {steps.map((s) => (
        <li key={s.stepNo} className="relative">
          <span
            className={`absolute -left-8 flex h-6 w-6 items-center justify-center rounded-full text-xs text-white ${
              s.errorMessage ? 'bg-slate-400' : 'bg-blue-600'
            }`}
          >
            {s.stepNo}
          </span>
          <p className="font-mono text-sm font-semibold text-blue-700">{s.toolName}</p>
          <p className="mt-0.5 break-all text-xs text-slate-500">{argsText(s.toolArgs)}</p>
          <p className={`mt-0.5 text-sm ${s.errorMessage ? 'text-red-600' : 'text-slate-700'}`}>
            {resultText(s)}
          </p>
        </li>
      ))}
      {summary && (
        <li className="relative">
          <span className="absolute -left-8 flex h-6 w-6 items-center justify-center rounded-full bg-red-600 text-xs text-white">
            {steps.length + 1}
          </span>
          <p className="text-sm font-semibold text-red-700">
            결론{fallbackReason ? ` (규칙 기반 — ${FALLBACK_LABEL[fallbackReason]})` : ''}
          </p>
          <p className="mt-0.5 text-sm text-slate-700">{summary}</p>
        </li>
      )}
    </ol>
  );
}
