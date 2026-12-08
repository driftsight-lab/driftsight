'use client';

import { useMemo, useState } from 'react';

import { EmptyState, Panel } from '@/components/Panel';
import { dateTime, percent, score } from '@/lib/format';
import { useApiQuery } from '@/lib/useApiQuery';

import { axesFor, fetchPolicy, fetchSimulation, findCell, SIM_DAYS } from './data';
import { EffectCards } from './EffectCards';
import { PolicyForm } from './PolicyForm';
import { TradeoffChart } from './TradeoffChart';
import type { RoutingPolicy } from './types';

const SOURCE_LABEL: Record<RoutingPolicy['source'], string> = {
  default: '기동 시 초기값',
  console: '콘솔',
  deploy: '배포',
  injection: '주입 실험',
};

function CurrentPolicy({ policy }: { policy: RoutingPolicy }) {
  return (
    <p className="text-xs text-slate-500">
      현재 정책 τ {score(policy.threshold)} · r {percent(policy.sampleRate, 1)} ·{' '}
      {SOURCE_LABEL[policy.source]}
      {policy.changedAt && ` · ${dateTime(policy.changedAt)}`}
      {policy.changedBy && ` · ${policy.changedBy}`}
    </p>
  );
}

/** 2단 검사 라우팅 정책 화면 — docs/ui/06-routing-policy.png, api.md 6.1.1·6.2·6.3. */
export function RoutingPolicyView() {
  const policy = useApiQuery<RoutingPolicy>('routing-policy', fetchPolicy);
  // 적용 후에는 응답을 현재 정책으로 쓴다. 격자는 처음 불러온 정책 기준으로 한 번만 조회한다.
  const [applied, setApplied] = useState<RoutingPolicy | null>(null);
  const [pickThreshold, setPickThreshold] = useState<number | null>(null);
  const [pickSampleRate, setPickSampleRate] = useState<number | null>(null);

  const axes = useMemo(() => (policy.data ? axesFor(policy.data) : null), [policy.data]);
  const sim = useApiQuery(
    `routing-simulation:${JSON.stringify(axes)}`,
    () => (axes ? fetchSimulation(axes) : Promise.reject()),
    { enabled: axes !== null },
  );

  const current = applied ?? policy.data;

  const header = (
    <header>
      <h1 className="text-2xl font-bold text-slate-900">2단 검사 라우팅 정책</h1>
      <p className="mt-1 text-sm text-slate-500">
        1단계 의심 임계값과 표본 비율을 조절하며 누락률과 비용의 균형점을 찾는다
      </p>
    </header>
  );

  if (policy.error) {
    return (
      <div className="space-y-6">
        {header}
        <p className="text-sm text-red-600">{policy.error.message}</p>
      </div>
    );
  }
  if (!current || !axes) {
    return (
      <div className="space-y-6">
        {header}
        <p className="text-sm text-slate-500">불러오는 중…</p>
      </div>
    );
  }

  const threshold = pickThreshold ?? current.threshold;
  const sampleRate = pickSampleRate ?? current.sampleRate;
  const cell = sim.data ? findCell(sim.data.grid, threshold, sampleRate) : null;

  const reset = () => {
    setPickThreshold(null);
    setPickSampleRate(null);
  };

  return (
    <div className="space-y-6">
      {header}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,24rem)_minmax(0,1fr)]">
        <Panel title="정책 설정">
          <CurrentPolicy policy={current} />
          <div className="mt-4">
            <PolicyForm
              current={current}
              axes={axes}
              threshold={threshold}
              sampleRate={sampleRate}
              onThreshold={setPickThreshold}
              onSampleRate={setPickSampleRate}
              onReset={reset}
              onApplied={(next) => {
                setApplied(next);
                reset();
              }}
            />
          </div>
        </Panel>
        <Panel
          title="누락률 vs 비용"
          aside={
            sim.data
              ? `최근 ${SIM_DAYS}일 · 표본 ${sim.data.traceCount.toLocaleString('ko-KR')}건으로 재계산`
              : `최근 ${SIM_DAYS}일 결과로 재계산`
          }
        >
          {sim.loading && <p className="text-sm text-slate-500">시뮬레이션을 불러오는 중…</p>}
          {sim.error && <p className="text-sm text-red-600">{sim.error.message}</p>}
          {sim.data && !sim.loading && (
            <TradeoffChart
              sim={sim.data}
              sampleRates={axes.sampleRates}
              selected={{ threshold, sampleRate }}
            />
          )}
        </Panel>
      </div>
      <Panel title="선택한 설정의 예상 효과">
        {sim.data ? (
          <>
            {cell ? (
              <EffectCards cell={cell} fullJudgeCostUsd={sim.data.baseline.fullJudgeCostUsd} />
            ) : (
              <EmptyState>
                최근 {SIM_DAYS}일에 1단계 결과가 있는 트레이스가 없어 계산할 수 없습니다.
              </EmptyState>
            )}
            <p className="mt-4 text-xs text-slate-500">※ {sim.data.note}</p>
          </>
        ) : sim.error ? (
          <EmptyState>시뮬레이션을 불러오지 못해 계산할 수 없습니다.</EmptyState>
        ) : (
          <p className="text-sm text-slate-500">불러오는 중…</p>
        )}
      </Panel>
    </div>
  );
}
