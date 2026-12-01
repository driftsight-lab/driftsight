import Link from 'next/link';

import { EmptyState } from '@/components/Panel';

import { FALLBACK_LABEL } from './labels';
import type { CauseCandidate, FallbackReason } from './types';

const MAX_TRACE_LINKS = 3;

function ConfidenceBadge({ confidence }: { confidence: number | null }) {
  if (confidence === null) {
    return (
      <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-600">
        규칙 기반
      </span>
    );
  }
  const [text, className] =
    confidence >= 0.7
      ? ['신뢰도 높음', 'bg-red-100 text-red-700']
      : confidence >= 0.4
        ? ['신뢰도 중간', 'bg-amber-100 text-amber-800']
        : ['신뢰도 낮음', 'bg-slate-100 text-slate-600'];
  return (
    <span
      className={`whitespace-nowrap rounded-full px-2 py-0.5 text-xs ${className}`}
      title={confidence.toFixed(2)}
    >
      {text}
    </span>
  );
}

/** 원인 변경 후보(순위 순) — api.md 5.3 `causeCandidates[]`. */
export function CauseCandidates({
  candidates,
  fallbackReason,
  investigating,
}: {
  candidates: CauseCandidate[];
  fallbackReason: FallbackReason | null;
  investigating: boolean;
}) {
  return (
    <div className="space-y-3">
      {fallbackReason && (
        <p className="rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-800">
          에이전트 대신 규칙 기반 결과(감지 직전 변경)입니다 — {FALLBACK_LABEL[fallbackReason]}
        </p>
      )}
      {candidates.length === 0 ? (
        <EmptyState>
          {investigating
            ? '원인 분석이 끝나면 표시됩니다.'
            : '조사 범위 안에 원인 후보가 없습니다.'}
        </EmptyState>
      ) : (
        <ol className="space-y-3">
          {candidates.map((c) => (
            <li key={c.changeId} className="rounded-lg border border-slate-200 p-3">
              <div className="flex items-start justify-between gap-2">
                <p className="font-semibold text-slate-900">
                  {c.rank}. {c.label}
                </p>
                <ConfidenceBadge confidence={c.confidence} />
              </div>
              <p className="mt-1 text-sm text-slate-600">근거: {c.evidence}</p>
              {c.evidenceTraceIds.length > 0 && (
                <p className="mt-1 flex flex-wrap gap-x-3 text-xs">
                  <span className="text-slate-500">근거 응답 {c.evidenceTraceIds.length}건</span>
                  {c.evidenceTraceIds.slice(0, MAX_TRACE_LINKS).map((id) => (
                    <Link
                      key={id}
                      href={`/traces?id=${encodeURIComponent(id)}`}
                      className="font-mono text-blue-700 hover:underline"
                    >
                      {id.slice(0, 8)}
                    </Link>
                  ))}
                </p>
              )}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
