'use client';

import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ReferenceDot,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  type TooltipProps,
  XAxis,
  YAxis,
} from 'recharts';

import { EmptyState } from '@/components/Panel';
import { percent, score, usd } from '@/lib/format';

import { perDay, sameValue, SIM_DAYS } from './data';
import type { RoutingSimulation } from './types';

// 차트 색은 globals.css의 CSS 변수(디자인 토큰)를 쓴다. `r`이 클수록 진한 선이다.
// 범례 아이콘은 투명도를 반영하지 않아 선마다 점선 모양을 달리해 범례에서도 구분한다.
const DASHES = ['', '8 4', '4 4', '2 3', '12 4 2 4', '1 3'];
const COLOR = {
  line: 'var(--chart-line)',
  selected: 'var(--chart-drift)',
  baseline: 'var(--chart-deferred)',
};

interface Point {
  /** 하루 평균 비용(USD) */
  x: number;
  /** 누락률 */
  y: number;
  threshold: number;
  sampleRate: number;
}

interface Series {
  sampleRate: number;
  points: Point[];
}

/** `r`마다 선 하나. 비용이나 누락률이 없는 칸은 그리지 않는다(api.md 6.2). */
function toSeries(sim: RoutingSimulation, sampleRates: number[]): Series[] {
  return sampleRates
    .map((r) => ({
      sampleRate: r,
      points: sim.grid
        .filter((c) => sameValue(c.sampleRate, r))
        .flatMap((c) => {
          const x = perDay(c.estimatedCostUsd);
          return x === null || c.missRate === null
            ? []
            : [{ x, y: c.missRate, threshold: c.threshold, sampleRate: c.sampleRate }];
        })
        .sort((a, b) => a.x - b.x),
    }))
    .filter((s) => s.points.length > 0);
}

function isPoint(value: unknown): value is Point {
  return typeof value === 'object' && value !== null && 'x' in value && 'threshold' in value;
}

function PointTooltip({ active, payload }: TooltipProps<number, string>) {
  const point: unknown = payload?.[0]?.payload;
  if (!active || !isPoint(point)) return null;
  return (
    <div className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs shadow">
      <p className="font-semibold text-slate-900">
        τ {score(point.threshold)} · r {percent(point.sampleRate, 0)}
      </p>
      <p className="text-slate-600">일일 비용 {usd(point.x)}</p>
      <p className="text-slate-600">누락률 {percent(point.y)}</p>
    </div>
  );
}

function emptyReason(sim: RoutingSimulation): string {
  if (sim.grid.length === 0) return `최근 ${SIM_DAYS}일에 1단계 결과가 있는 트레이스가 없습니다.`;
  if (sim.baseline.fullJudgeCostUsd === null) {
    return `최근 ${SIM_DAYS}일에 2단계 결과가 없어 비용을 계산할 수 없습니다.`;
  }
  return '무작위 표본으로 2단계를 받은 결과가 없어 누락률을 계산할 수 없습니다.';
}

/** 누락률–비용 곡선 — x 하루 평균 비용, y 누락률(낮을수록 좋음). */
export function TradeoffChart({
  sim,
  sampleRates,
  selected,
}: {
  sim: RoutingSimulation;
  sampleRates: number[];
  selected: { threshold: number; sampleRate: number };
}) {
  const series = toSeries(sim, sampleRates);
  if (series.length === 0) return <EmptyState>{emptyReason(sim)}</EmptyState>;

  const selectedPoint = series
    .flatMap((s) => s.points)
    .find(
      (p) =>
        sameValue(p.threshold, selected.threshold) && sameValue(p.sampleRate, selected.sampleRate),
    );
  const fullDaily = perDay(sim.baseline.fullJudgeCostUsd);
  const maxRate = Math.max(...sampleRates, 0.01);

  return (
    <div className="h-80 w-full">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart margin={{ top: 16, right: 24, bottom: 16, left: 8 }}>
          <CartesianGrid strokeDasharray="3 3" />
          <XAxis
            dataKey="x"
            type="number"
            domain={[0, 'auto']}
            tickFormatter={(v: number) => usd(v)}
            fontSize={12}
            label={{
              value: `일일 LLM 채점 비용 (최근 ${SIM_DAYS}일 평균)`,
              position: 'bottom',
              fontSize: 12,
            }}
          />
          <YAxis
            dataKey="y"
            type="number"
            domain={[0, 'auto']}
            tickFormatter={(v: number) => percent(v, 0)}
            fontSize={12}
            width={48}
            label={{ value: '누락률', angle: -90, position: 'insideLeft', fontSize: 12 }}
          />
          <Tooltip content={<PointTooltip />} />
          <Legend verticalAlign="top" height={28} />
          {series.map((s, i) => (
            <Line
              key={s.sampleRate}
              data={s.points}
              dataKey="y"
              name={`r ${percent(s.sampleRate, 0)}`}
              stroke={COLOR.line}
              strokeOpacity={0.3 + 0.7 * (s.sampleRate / maxRate)}
              strokeDasharray={DASHES[i % DASHES.length]}
              legendType="plainline"
              dot={{ r: 3 }}
              isAnimationActive={false}
            />
          ))}
          {fullDaily !== null && (
            <ReferenceLine
              x={fullDaily}
              stroke={COLOR.baseline}
              strokeDasharray="4 4"
              ifOverflow="extendDomain"
              label={{ value: '전수 LLM 검사', position: 'insideTopRight', fontSize: 11 }}
            />
          )}
          {selectedPoint && (
            <ReferenceDot
              x={selectedPoint.x}
              y={selectedPoint.y}
              r={7}
              fill={COLOR.selected}
              stroke="none"
              label={{ value: '선택한 설정', position: 'top', fontSize: 11 }}
            />
          )}
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}
