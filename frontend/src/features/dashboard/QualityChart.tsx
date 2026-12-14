'use client';

import type { ReactElement } from 'react';
import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';

import { dateTime, score } from '@/lib/format';
import type { TimeRange } from '@/lib/period';

import type { MetricsTimeseries } from './types';

interface ChartPoint {
  t: number;
  value: number | null;
  deferred: boolean;
  isDrift: boolean;
  sampleCount: number;
}

// 차트 색은 globals.css의 CSS 변수(디자인 토큰)를 쓴다.
const COLOR = {
  line: 'var(--chart-line)',
  drift: 'var(--chart-drift)',
  deferred: 'var(--chart-deferred)',
  change: 'var(--chart-change)',
};

interface DotProps {
  cx?: number;
  cy?: number;
  index?: number;
  payload?: ChartPoint;
}

/** 판정 보류 창은 회색, 저하 판정 창은 빨간 점(api.md 2.3 프론트 계약). */
function renderDot({ cx, cy, index, payload }: DotProps): ReactElement {
  if (cx === undefined || cy === undefined || !payload || payload.value === null) {
    return <g key={`dot-${index}`} />;
  }
  const fill = payload.isDrift ? COLOR.drift : payload.deferred ? COLOR.deferred : COLOR.line;
  return <circle key={`dot-${index}`} cx={cx} cy={cy} r={3} fill={fill} />;
}

function timeTick(t: number): string {
  return dateTime(new Date(t).toISOString());
}

/** 품질 점수 시계열 + 버전 변경 시점 — api.md 2.3. */
export function QualityChart({ data, range }: { data: MetricsTimeseries; range: TimeRange }) {
  const points: ChartPoint[] = data.points.map((p) => ({
    t: Date.parse(p.windowStart),
    value: p.value,
    deferred: p.deferred,
    isDrift: p.isDrift,
    sampleCount: p.sampleCount,
  }));

  return (
    <div className="h-72 w-full">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={points} margin={{ top: 24, right: 16, bottom: 8, left: 0 }}>
          <CartesianGrid strokeDasharray="3 3" vertical={false} />
          <XAxis
            dataKey="t"
            type="number"
            scale="time"
            domain={[Date.parse(range.from), Date.parse(range.to)]}
            tickFormatter={timeTick}
            fontSize={12}
          />
          <YAxis domain={[0, 1]} fontSize={12} width={40} />
          <Tooltip
            labelFormatter={(t) => (typeof t === 'number' ? timeTick(t) : '')}
            formatter={(value, _name, item) => {
              const p = item.payload as ChartPoint;
              const note = p.deferred ? ' (판정 보류)' : p.isDrift ? ' (저하 판정)' : '';
              return [
                `${score(typeof value === 'number' ? value : null, 3)}${note} · 표본 ${p.sampleCount}건`,
                '품질 점수',
              ];
            }}
          />
          {data.annotations.map((a) => (
            <ReferenceLine
              key={a.changeId}
              x={Date.parse(a.changedAt)}
              stroke={COLOR.change}
              strokeDasharray="4 2"
              label={{ value: a.label, position: 'top', fontSize: 11, fill: COLOR.change }}
            />
          ))}
          <Line
            type="monotone"
            dataKey="value"
            stroke={COLOR.line}
            strokeWidth={2}
            dot={renderDot}
            connectNulls
            isAnimationActive={false}
          />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}
