'use client';

import { useApiQuery } from '@/lib/useApiQuery';

import { BiasPanel } from './BiasPanel';
import { ConfusionMatrix } from './ConfusionMatrix';
import { getJudgeReliability } from './data';
import { DisagreementList } from './DisagreementList';
import { kappaLabel, percent } from './format';
import { StatCard } from './StatCard';
import type { JudgeReliability } from './types';

function EmptyState() {
  return (
    <section className="mt-6 rounded-xl border border-dashed border-slate-300 bg-white p-10 text-center">
      <h2 className="text-lg font-semibold text-slate-800">실험 전</h2>
      <p className="mt-2 text-sm text-slate-600">아직 채점자 신뢰도 실험 결과가 없습니다.</p>
    </section>
  );
}

function ResultBody({ data }: { data: JudgeReliability }) {
  const { agreementRateWithTies, humanAgreementRate, cohensKappa } = data;
  const swapConsistency = data.positionBias.swapConsistency;
  const longerWinRate = data.lengthBias.longerWinRate;

  return (
    <>
      <div className="mt-6 grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
        <StatCard
          title="사람과의 일치율 (무승부 포함)"
          value={percent(agreementRateWithTies)}
          aside={`사람끼리 ${percent(humanAgreementRate)}`}
          note={`무승부 제외 시 ${percent(data.agreementRate)}`}
          tone={
            agreementRateWithTies !== null &&
            humanAgreementRate !== null &&
            agreementRateWithTies >= humanAgreementRate
              ? 'good'
              : 'neutral'
          }
        />
        <StatCard
          title="Cohen's kappa"
          value={cohensKappa === null ? '—' : cohensKappa.toFixed(2)}
          note={kappaLabel(cohensKappa)}
          tone={cohensKappa === null ? 'neutral' : cohensKappa > 0.6 ? 'good' : 'warn'}
        />
        <StatCard
          title="순서 편향"
          value={percent(swapConsistency === null ? null : 1 - swapConsistency)}
          note="순서를 바꾸면 판정이 뒤집힘"
          tone={swapConsistency === null ? 'neutral' : 'warn'}
        />
        <StatCard
          title="길이 편향"
          value={percent(longerWinRate)}
          note="더 긴 답변이 이긴 비율 (50%면 편향 없음)"
          tone={longerWinRate !== null && Math.abs(longerWinRate - 0.5) > 0.1 ? 'warn' : 'neutral'}
        />
      </div>

      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-2">
        {data.confusionMatrix && <ConfusionMatrix data={data.confusionMatrix} />}
        <BiasPanel swapConsistency={swapConsistency} longerWinRate={longerWinRate} />
      </div>

      <div className="mt-4">
        <DisagreementList items={data.disagreements} />
      </div>
    </>
  );
}

/**
 * 채점자 신뢰도 화면 — docs/ui/05-judge-reliability.png, api.md 8.2.
 * 표본 0건(결과 없음)이면 "실험 전", 조회 실패면 오류 문구를 표시한다(api.md 8.2).
 */
export function JudgeReliabilityView() {
  const { data, error, loading } = useApiQuery<JudgeReliability>(
    'judge-reliability',
    getJudgeReliability,
  );
  const hasResult = !error && data !== null && data.sampleCount > 0;

  return (
    <main className="min-h-screen bg-slate-50 px-8 py-8">
      <header>
        <h1 className="text-2xl font-bold text-slate-900">채점자 신뢰도</h1>
        <p className="mt-1 text-sm text-slate-600">
          LLM 채점자(2단계)가 사람 평가와 얼마나 일치하는지 검증 · 기준: MT-Bench 사람 평가
        </p>
        {hasResult && (
          <p className="mt-2 text-xs text-slate-500">
            채점자 {data.judgeKey} · 표본 {data.sampleCount}쌍
          </p>
        )}
      </header>

      {loading && !data && !error ? (
        <p className="mt-6 text-sm text-slate-500">불러오는 중…</p>
      ) : error ? (
        <p className="mt-6 text-sm text-red-600">{error.message}</p>
      ) : hasResult ? (
        <ResultBody data={data} />
      ) : (
        <EmptyState />
      )}
    </main>
  );
}
