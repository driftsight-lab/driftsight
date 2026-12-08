import { percent, usd } from '@/lib/format';

import { perDay, SIM_DAYS } from './data';
import type { SimulationCell } from './types';

function Card({ title, value, sub }: { title: string; value: string; sub: string }) {
  return (
    <div>
      <p className="text-sm text-slate-500">{title}</p>
      <p className="mt-1 text-3xl font-bold text-slate-900">{value}</p>
      <p className="mt-1 text-xs text-slate-500">{sub}</p>
    </div>
  );
}

/** 선택한 설정의 예상 효과 — api.md 6.2 격자 한 칸. 비용은 조회 기간 합계를 하루치로 나눈다. */
export function EffectCards({
  cell,
  fullJudgeCostUsd,
}: {
  cell: SimulationCell | null;
  fullJudgeCostUsd: number | null;
}) {
  return (
    <div className="grid grid-cols-2 gap-6 lg:grid-cols-4">
      <Card
        title="2단계로 보내는 비율"
        value={percent(cell ? 1 - cell.savingRate : null)}
        sub="전수 검사 대비"
      />
      <Card
        title="예상 누락률"
        value={percent(cell?.missRate)}
        sub={
          cell && cell.missRate === null
            ? '무작위 표본 결과가 없어 계산할 수 없음'
            : '낮을수록 좋음 · 무작위 표본 기반 추정'
        }
      />
      <Card
        title="일일 LLM 채점 비용"
        value={usd(perDay(cell?.estimatedCostUsd ?? null))}
        sub={`최근 ${SIM_DAYS}일 평균 · 전수 검사 ${usd(perDay(fullJudgeCostUsd))}`}
      />
      <Card title="예상 절감률" value={percent(cell?.savingRate)} sub="2단계 호출 수 기준" />
    </div>
  );
}
