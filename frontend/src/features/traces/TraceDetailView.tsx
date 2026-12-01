import type { ReactNode } from 'react';

import { EmptyState } from '@/components/Panel';
import { latency, score, usd } from '@/lib/format';

import { splitByHighlights } from './highlight';
import { LabelBadge, ROUTED_TEXT } from './labels';
import type { TraceDetail, TraceEvaluation } from './types';

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <h3 className="text-xs font-semibold text-slate-500">{title}</h3>
      <div className="mt-1">{children}</div>
    </section>
  );
}

function Truncated({ show }: { show: boolean }) {
  if (!show) return null;
  return <span className="ml-1 rounded bg-slate-200 px-1.5 text-xs text-slate-600">잘림</span>;
}

function HighlightedAnswer({ answer, spans }: { answer: string; spans: TraceEvaluation['spans'] }) {
  return (
    <p className="whitespace-pre-wrap leading-7 text-slate-900">
      {splitByHighlights(answer, spans ?? []).map((seg, i) =>
        seg.highlighted ? (
          <mark key={i} className="rounded bg-red-100 px-0.5 font-semibold text-red-700">
            {seg.text}
          </mark>
        ) : (
          <span key={i}>{seg.text}</span>
        ),
      )}
    </p>
  );
}

/** 1단계 카드 — 점수는 높을수록 환각 의심(erd.md 1장 점수 방향). */
function Stage1Card({ e }: { e: TraceEvaluation }) {
  return (
    <div className="rounded-lg border border-slate-200 p-4">
      <div className="flex items-center justify-between">
        <h4 className="font-semibold text-slate-900">1단계 · 경량 환각 탐지</h4>
        <LabelBadge label={e.label} />
      </div>
      <p className="mt-2 text-sm text-slate-700">
        환각 의심 점수 <strong>{score(e.score, 3)}</strong> · 의심 구간 {e.spans?.length ?? 0}개
      </p>
      <p className="mt-1 text-sm text-slate-700">{ROUTED_TEXT[e.routedReason]}</p>
      <p className="mt-2 text-xs text-slate-500">{e.evaluatorKey}</p>
    </div>
  );
}

/** 2단계 카드 — 점수는 높을수록 좋음. */
function Stage2Card({ e }: { e: TraceEvaluation }) {
  return (
    <div className="rounded-lg border border-slate-200 p-4">
      <div className="flex items-center justify-between">
        <h4 className="font-semibold text-slate-900">2단계 · LLM 정밀 채점</h4>
        <LabelBadge label={e.label} />
      </div>
      <p className="mt-2 text-sm text-slate-700">
        품질 점수 <strong>{score(e.score, 2)}</strong> · 채점 비용 {usd(e.costUsd)}
      </p>
      {e.reason && <p className="mt-1 text-sm text-slate-700">판정 이유: {e.reason}</p>}
      <p className="mt-2 text-xs text-slate-500">{e.evaluatorKey}</p>
    </div>
  );
}

function Meta({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div>
      <dt className="text-xs text-slate-500">{label}</dt>
      <dd className="mt-0.5 font-semibold text-slate-900">{value}</dd>
    </div>
  );
}

/** 트레이스 상세 — api.md 3.3. */
export function TraceDetailView({ trace }: { trace: TraceDetail }) {
  const stage1 = trace.evaluations.filter((e) => e.stage === 1);
  const stage2 = trace.evaluations.filter((e) => e.stage === 2);
  // 하이라이트는 1단계 탐지 구간이다. 평가자가 여럿이면 모두 합쳐 표시한다.
  const spans = stage1.flatMap((e) => e.spans ?? []);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
        <span className="font-mono">{trace.traceId}</span>
        {trace.status === 'ERROR' && (
          <span className="rounded bg-red-100 px-1.5 text-red-700">응답 생성 실패</span>
        )}
        {trace.injectionRunId && (
          <span className="rounded bg-amber-100 px-1.5 text-amber-700">
            주입 실험 {trace.injectionRunId.slice(0, 8)}
          </span>
        )}
      </div>

      <Section title="질문">
        <p className="whitespace-pre-wrap text-slate-900">
          {trace.question}
          <Truncated show={trace.truncated.question} />
        </p>
      </Section>

      <Section title={`검색된 문맥 (${trace.contexts?.length ?? 0}건)`}>
        {trace.contexts && trace.contexts.length > 0 ? (
          <ul className="space-y-1 text-sm text-slate-700">
            {trace.contexts.map((c, i) => (
              <li key={i}>
                · <span className="text-slate-500">{c.docId ?? '문서 ID 없음'}</span>
                {c.score !== null && <span className="text-slate-500"> ({score(c.score, 3)})</span>}
                : {c.text}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-slate-500">문맥 없음</p>
        )}
        <Truncated show={trace.truncated.contexts} />
      </Section>

      <Section title="응답 (근거 없는 구간 표시)">
        <div className="rounded-lg border border-slate-200 p-4">
          {trace.answer === null ? (
            <p className="text-sm text-slate-500">응답 없음</p>
          ) : (
            <HighlightedAnswer answer={trace.answer} spans={spans} />
          )}
          <Truncated show={trace.truncated.answer} />
        </div>
      </Section>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <div className="space-y-3">
          {stage1.length > 0 ? (
            stage1.map((e) => <Stage1Card key={`1-${e.evaluatorKey}`} e={e} />)
          ) : (
            <EmptyState>1단계 검사 전입니다.</EmptyState>
          )}
        </div>
        <div className="space-y-3">
          {stage2.length > 0 ? (
            stage2.map((e) => <Stage2Card key={`2-${e.evaluatorKey}`} e={e} />)
          ) : (
            <EmptyState>2단계로 전달되지 않은 요청입니다.</EmptyState>
          )}
        </div>
      </div>

      <Section title="메타 정보">
        <dl className="grid grid-cols-2 gap-4 rounded-lg border border-slate-200 p-4 text-sm md:grid-cols-3">
          <Meta label="프롬프트" value={trace.versions?.prompt?.name ?? '–'} />
          <Meta label="모델" value={trace.versions?.model?.name ?? '–'} />
          <Meta label="검색 설정" value={trace.versions?.retrieval?.name ?? '–'} />
          <Meta
            label="토큰"
            value={`입 ${trace.usage.inputTokens.toLocaleString()} / 출 ${trace.usage.outputTokens.toLocaleString()}`}
          />
          <Meta label="지연" value={latency(trace.latencyMs)} />
          <Meta label="생성 비용" value={usd(trace.costUsd)} />
        </dl>
      </Section>

      {trace.spans && trace.spans.length > 0 && (
        <Section title="처리 단계">
          <table className="w-full text-left text-sm">
            <tbody>
              {trace.spans.map((s, i) => (
                <tr key={i} className="border-t border-slate-100">
                  <td className="py-1 text-slate-800">{s.name}</td>
                  <td className="py-1 text-xs text-slate-500">{s.kind}</td>
                  <td className="py-1 text-right text-slate-700">{latency(s.durationMs)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Section>
      )}
    </div>
  );
}
