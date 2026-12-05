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

import type { IncidentDetail } from './types';

interface ChartPoint {
  t: number;
  value: number | null;
  isDrift: boolean;
  sampleCount: number;
}

// 차트 색은 globals.css의 CSS 변수(디자인 토큰)를 쓴다.
const COLOR = {
  line: 'var(--chart-line)',
  drift: 'var(--chart-drift)',
  change: 'var(--chart-change)',
};

interface DotProps {
  cx?: number;
  cy?: number;
  index?: number;
  payload?: ChartPoint;
}

function renderDot({ cx, cy, index, payload }: DotProps): ReactElement {
  if (cx === undefined || cy === undefined || !payload || payload.value === null) {
    return <g key={`dot-${index}`} />;
  }
  return (
    <circle
      key={`dot-${index}`}
      cx={cx}
      cy={cy}
      r={payload.isDrift ? 4 : 2}
      fill={payload.isDrift ? COLOR.drift : COLOR.line}
    />
  );
}

function timeTick(t: number): string {
  return dateTime(new Date(t).toISOString());
}

function changeLabel(c: IncidentDetail['changes'][number]): string {
  return `${c.kind}: ${c.fromVersion ? `${c.fromVersion.name} → ` : ''}${c.toVersion.name}`;
}

/**
 * 인시던트 품질 타임라인 — api.md 5.3 `timeline[]`·`changes[]`.
 * 빨간 실선은 저하 시작 추정 시각, 주황 점선은 같은 구간의 버전 변경이다.
 */
export function IncidentTimeline({ incident }: { incident: IncidentDetail }) {
  const points: ChartPoint[] = incident.timeline.map((p) => ({
    t: Date.parse(p.windowStart),
    value: p.value,
    isDrift: p.isDrift,
    sampleCount: p.sampleCount,
  }));
  const start = incident.estimatedStartAt ? Date.parse(incident.estimatedStartAt) : null;
  const times = [
    ...points.map((p) => p.t),
    ...incident.changes.map((c) => Date.parse(c.changedAt)),
    ...(start === null ? [] : [start]),
  ];

  return (
    <div className="h-72 w-full">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={points} margin={{ top: 28, right: 16, bottom: 8, left: 0 }}>
          <CartesianGrid strokeDasharray="3 3" vertical={false} />
          <XAxis
            dataKey="t"
            type="number"
            scale="time"
            domain={[Math.min(...times), Math.max(...times)]}
            tickFormatter={timeTick}
            fontSize={12}
          />
          <YAxis domain={[0, 1]} fontSize={12} width={40} />
          <Tooltip
            labelFormatter={(t) => (typeof t === 'number' ? timeTick(t) : '')}
            formatter={(value, _name, item) => {
              const p = item.payload as ChartPoint;
              const note = p.isDrift ? ' (저하 판정)' : '';
              return [
                `${score(typeof value === 'number' ? value : null, 3)}${note} · 표본 ${p.sampleCount}건`,
                incident.metric,
              ];
            }}
          />
          {incident.changes.map((c) => (
            <ReferenceLine
              key={c.changeId}
              x={Date.parse(c.changedAt)}
              stroke={COLOR.change}
              strokeDasharray="4 2"
              label={{ value: changeLabel(c), position: 'top', fontSize: 11, fill: COLOR.change }}
            />
          ))}
          {start !== null && (
            <ReferenceLine
              x={start}
              stroke={COLOR.drift}
              label={{
                value: `하락 시작 ${timeTick(start)}`,
                position: 'insideTopRight',
                fontSize: 11,
                fill: COLOR.drift,
              }}
            />
          )}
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
