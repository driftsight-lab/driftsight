import { EmptyState } from '@/components/Panel';
import { percent, usd } from '@/lib/format';

import type { MetricsCost } from './types';

/** 버전별 비용과 전수 채점 대비 절감률 — api.md 2.4. 전수 채점 비용은 추정값임을 표시한다. */
export function CostPanel({ cost }: { cost: MetricsCost }) {
  return (
    <div className="space-y-4">
      <dl className="grid grid-cols-2 gap-3 text-sm">
        <div className="rounded-lg bg-slate-50 p-3">
          <dt className="text-slate-500">전수 채점 시 검사 비용 (추정)</dt>
          <dd className="mt-1 text-lg font-semibold text-slate-900">
            {usd(cost.projectedFullJudgeCostUsd)}
          </dd>
        </div>
        <div className="rounded-lg bg-slate-50 p-3">
          <dt className="text-slate-500">검사 비용 절감률</dt>
          <dd className="mt-1 text-lg font-semibold text-emerald-700">
            {percent(cost.savingRate)}
          </dd>
        </div>
      </dl>
      {cost.projectedFullJudgeCostUsd === null && (
        <p className="text-xs text-slate-500">
          기간 내 2단계 채점이 없어 전수 채점 비용을 추정할 수 없습니다.
        </p>
      )}
      {cost.items.length === 0 ? (
        <EmptyState>기간 내 요청이 없습니다.</EmptyState>
      ) : (
        <table className="w-full text-left text-sm">
          <thead className="text-xs text-slate-500">
            <tr>
              <th className="py-1 font-normal">프롬프트 버전</th>
              <th className="py-1 text-right font-normal">요청</th>
              <th className="py-1 text-right font-normal">생성</th>
              <th className="py-1 text-right font-normal">검사</th>
              <th className="py-1 text-right font-normal">2단계</th>
            </tr>
          </thead>
          <tbody>
            {cost.items.map((item) => (
              <tr key={item.key ?? 'none'} className="border-t border-slate-100">
                <td className="py-1.5 text-slate-800">{item.label ?? '버전 없음'}</td>
                <td className="py-1.5 text-right">{item.traceCount.toLocaleString()}</td>
                <td className="py-1.5 text-right">{usd(item.generationCostUsd)}</td>
                <td className="py-1.5 text-right">{usd(item.evaluationCostUsd)}</td>
                <td className="py-1.5 text-right">{item.stage2Count.toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
