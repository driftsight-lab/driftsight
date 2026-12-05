import { EmptyState } from '@/components/Panel';
import { percent } from '@/lib/format';

import type { RoutedReason, RoutingDistribution } from './types';

// Tailwind는 완성된 클래스 문자열만 빌드에 넣으므로 막대 색 클래스를 통째로 적는다.
const ROWS: { reason: RoutedReason; label: string; bar: string }[] = [
  {
    reason: 'threshold',
    label: '임계값 초과 (τ)',
    bar: '[&::-moz-progress-bar]:bg-red-500 [&::-webkit-progress-value]:bg-red-500',
  },
  {
    reason: 'sample',
    label: '무작위 표본 (r)',
    bar: '[&::-moz-progress-bar]:bg-amber-500 [&::-webkit-progress-value]:bg-amber-500',
  },
  {
    reason: 'none',
    label: '2단계 미전달 (검사 전 포함)',
    bar: '[&::-moz-progress-bar]:bg-slate-400 [&::-webkit-progress-value]:bg-slate-400',
  },
];

/** 2단계 라우팅 사유 분포 — `routed_reason` 3종의 건수와 비율. */
export function RoutingPanel({ distribution }: { distribution: RoutingDistribution }) {
  const total = distribution.threshold + distribution.sample + distribution.none;
  if (total === 0) return <EmptyState>기간 내 요청이 없습니다.</EmptyState>;
  return (
    <ul className="space-y-3 text-sm">
      {ROWS.map(({ reason, label, bar }) => {
        const count = distribution[reason];
        const ratio = count / total;
        return (
          <li key={reason}>
            <div className="flex justify-between text-slate-700">
              <span>{label}</span>
              <span>
                {count.toLocaleString()}건 · {percent(ratio)}
              </span>
            </div>
            <progress
              value={count}
              max={total}
              aria-label={label}
              className={`mt-1 h-2 w-full appearance-none overflow-hidden rounded bg-slate-100 [&::-webkit-progress-bar]:bg-slate-100 ${bar}`}
            />
          </li>
        );
      })}
    </ul>
  );
}
