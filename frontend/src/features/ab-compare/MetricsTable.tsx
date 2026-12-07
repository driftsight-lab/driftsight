import { latency, percent, score, usd } from '@/lib/format';

import type { CompareSide, Significance } from './types';

const EMPTY = '–';

interface Row {
  label: string;
  a: string;
  b: string;
  diff: string;
  /** B − A. 강조색 방향 판단에만 쓴다. */
  delta: number | null;
  /** 품질 점수만 검정 대상이다(api.md 4.4 `significance`). */
  tested: boolean;
}

function delta(a: number | null, b: number | null): number | null {
  return a === null || b === null ? null : b - a;
}

function signed(value: number | null, text: (abs: number) => string): string {
  if (value === null) return EMPTY;
  if (value === 0) return `0 (${text(0)})`;
  return `${value > 0 ? '▲' : '▼'} ${text(Math.abs(value))}`;
}

function relative(a: number | null, d: number | null): string {
  return a === null || d === null || a === 0
    ? ''
    : ` (${d > 0 ? '+' : '−'}${Math.abs((d / a) * 100).toFixed(1)}%)`;
}

function rows(a: CompareSide, b: CompareSide): Row[] {
  const dScore = delta(a.meanScore, b.meanScore);
  const dHalluc = delta(a.hallucinationRate, b.hallucinationRate);
  const dLatency = delta(a.p95LatencyMs, b.p95LatencyMs);
  const dCost = delta(a.avgCostUsd, b.avgCostUsd);
  return [
    {
      label: '평균 품질 점수',
      a: score(a.meanScore),
      b: score(b.meanScore),
      diff: signed(dScore, (v) => v.toFixed(2)),
      delta: dScore,
      tested: true,
    },
    {
      label: '환각 비율',
      a: percent(a.hallucinationRate),
      b: percent(b.hallucinationRate),
      diff: signed(dHalluc, (v) => `${(v * 100).toFixed(1)}%p`),
      delta: dHalluc,
      tested: false,
    },
    {
      label: 'p95 지연',
      a: latency(a.p95LatencyMs),
      b: latency(b.p95LatencyMs),
      diff: signed(dLatency, (v) => latency(v)),
      delta: dLatency,
      tested: false,
    },
    {
      label: '요청당 비용',
      a: usd(a.avgCostUsd),
      b: usd(b.avgCostUsd),
      diff: dCost === null ? EMPTY : signed(dCost, (v) => usd(v)) + relative(a.avgCostUsd, dCost),
      delta: dCost,
      tested: false,
    },
  ];
}

/** 유의할 때만 품질 점수 차이에 색을 칠한다(api.md 4.4 프론트 계약). */
function diffClass(row: Row, sig: Significance): string {
  if (!row.tested || !sig.isSignificant || row.delta === null || row.delta === 0) {
    return 'text-slate-700';
  }
  return row.delta < 0 ? 'font-semibold text-red-600' : 'font-semibold text-emerald-600';
}

function SignificanceCell({ row, sig }: { row: Row; sig: Significance }) {
  if (!row.tested) return <span className="text-xs text-slate-400">검정 없음</span>;
  if (sig.pValue === null) return <span className="text-xs text-slate-500">{sig.note}</span>;
  const p = sig.pValue < 0.001 ? 'p<0.001' : `p=${sig.pValue.toFixed(3)}`;
  return sig.isSignificant ? (
    <span className="rounded-full bg-red-50 px-2.5 py-1 text-xs font-semibold text-red-600">
      유의함 ({p})
    </span>
  ) : (
    <span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs text-slate-600">
      유의하지 않음 ({p})
    </span>
  );
}

/** 지표 비교 표 — 차이는 B − A. */
export function MetricsTable({
  a,
  b,
  significance,
}: {
  a: CompareSide;
  b: CompareSide;
  significance: Significance;
}) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-slate-200 text-left text-xs text-slate-500">
            <th className="py-2 pr-4 font-medium">지표</th>
            <th className="py-2 pr-4 font-medium">
              A ({a.versionName}) · {a.sampleCount.toLocaleString('ko-KR')}건
            </th>
            <th className="py-2 pr-4 font-medium">
              B ({b.versionName}) · {b.sampleCount.toLocaleString('ko-KR')}건
            </th>
            <th className="py-2 pr-4 font-medium">차이 (B − A)</th>
            <th className="py-2 font-medium">유의성</th>
          </tr>
        </thead>
        <tbody>
          {rows(a, b).map((row) => (
            <tr key={row.label} className="border-b border-slate-100 last:border-0">
              <td className="py-3 pr-4 font-semibold text-slate-900">{row.label}</td>
              <td className="py-3 pr-4 text-slate-700">{row.a}</td>
              <td className="py-3 pr-4 text-slate-700">{row.b}</td>
              <td className={`py-3 pr-4 ${diffClass(row, significance)}`}>{row.diff}</td>
              <td className="py-3">
                <SignificanceCell row={row} sig={significance} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="mt-3 text-xs text-slate-500">
        유의성 검정은 품질 점수에만 적용합니다 ({significance.testName}).
        {significance.pValue !== null && ` ${significance.note}`}
      </p>
    </div>
  );
}
