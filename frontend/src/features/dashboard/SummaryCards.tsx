import { latency, percent, score, usd } from '@/lib/format';

import type { MetricsSummary } from './types';

function Card({ title, value, note }: { title: string; value: string; note?: string }) {
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5">
      <h2 className="text-sm text-slate-500">{title}</h2>
      <p className="mt-2 text-3xl font-bold text-slate-900">{value}</p>
      {note && <p className="mt-1 text-xs text-slate-500">{note}</p>}
    </section>
  );
}

/** 요약 카드 — api.md 2.2. stage 2는 일부 표본이므로 전달 비율을 함께 표시한다. */
export function SummaryCards({ summary }: { summary: MetricsSummary }) {
  return (
    <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
      <Card
        title="평균 품질 점수"
        value={score(summary.avgQualityScore)}
        note={`요청 ${summary.traceCount.toLocaleString()}건 · 2단계 전달 ${percent(summary.stage2Ratio)}`}
      />
      <Card title="환각 의심 비율" value={percent(summary.hallucinationRate)} />
      <Card
        title="비용"
        value={usd(summary.totalCostUsd)}
        note={`생성 ${usd(summary.generationCostUsd)} · 검사 ${usd(summary.evaluationCostUsd)}`}
      />
      <Card title="응답 지연 p95" value={latency(summary.p95LatencyMs)} />
    </div>
  );
}
