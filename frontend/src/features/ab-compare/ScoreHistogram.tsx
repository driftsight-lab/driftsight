'use client';

import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';

import { EmptyState, Panel } from '@/components/Panel';
import { score } from '@/lib/format';

import type { CompareSide } from './types';

interface Bin {
  label: string;
  range: string;
  count: number;
}

/** 0.1 간격 10칸, 마지막 칸은 1.0 포함(api.md 4.4 비고). */
function toBins(histogram: number[]): Bin[] {
  return histogram.map((count, i) => {
    const lo = (i / 10).toFixed(1);
    const hi = ((i + 1) / 10).toFixed(1);
    return {
      label: lo,
      range: i === histogram.length - 1 ? `${lo}–${hi}` : `${lo}–${hi} 미만`,
      count,
    };
  });
}

/** 한 버전의 품질 점수 분포. 두 차트를 같은 눈금으로 보도록 `yMax`를 함께 받는다. */
export function ScoreHistogram({
  label,
  side,
  color,
  yMax,
}: {
  label: string;
  side: CompareSide;
  color: string;
  yMax: number;
}) {
  return (
    <Panel
      title={`점수 분포 — ${label} · ${side.versionName}`}
      aside={`표본 ${side.sampleCount.toLocaleString('ko-KR')}건`}
    >
      {side.sampleCount === 0 ? (
        <EmptyState>이 버전의 표본이 없습니다.</EmptyState>
      ) : (
        <>
          <p className="text-sm text-slate-600">
            평균{' '}
            <span className="text-lg font-semibold text-slate-900">{score(side.meanScore)}</span>
            <span className="ml-2 text-xs text-slate-500">표준편차 {score(side.stdScore)}</span>
          </p>
          <div className="mt-2 h-56 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart
                data={toBins(side.scoreHistogram)}
                margin={{ top: 8, right: 8, bottom: 0, left: 0 }}
              >
                <CartesianGrid strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="label" fontSize={11} interval={0} />
                <YAxis domain={[0, yMax]} allowDecimals={false} fontSize={11} width={40} />
                <Tooltip
                  formatter={(value) => [`${String(value)}건`, '건수']}
                  labelFormatter={(_, payload) => {
                    const bin: unknown = payload?.[0]?.payload;
                    return bin && typeof bin === 'object' && 'range' in bin
                      ? `품질 점수 ${String(bin.range)}`
                      : '';
                  }}
                />
                <Bar dataKey="count" fill={color} isAnimationActive={false} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </>
      )}
    </Panel>
  );
}
