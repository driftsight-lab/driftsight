'use client';

import { type ReactNode, useState } from 'react';

import { EmptyState, Panel } from '@/components/Panel';
import { fetchOpenIncidents } from '@/features/incidents/data';
import type { ApiQueryState } from '@/lib/useApiQuery';
import { type PeriodKey, PERIODS, rangeOf } from '@/lib/period';
import { useApiQuery } from '@/lib/useApiQuery';

import { CostPanel } from './CostPanel';
import {
  fetchCost,
  fetchRoutingDistribution,
  fetchSummary,
  fetchTimeseries,
  fetchVersionChanges,
} from './data';
import { QualityChart } from './QualityChart';
import { RecentIncidents } from './RecentIncidents';
import { RoutingPanel } from './RoutingPanel';
import { SummaryCards } from './SummaryCards';
import { VersionChanges } from './VersionChanges';

// api.md 2.3 — 창 길이가 5분이라 30초보다 자주 불러도 값이 바뀌지 않는다.
const TIMESERIES_POLL_MS = 30_000;

/** 로딩·오류·데이터 표시를 한 곳에서 처리한다. */
function Loadable<T>({ query, render }: { query: ApiQueryState<T>; render: (d: T) => ReactNode }) {
  if (query.data) return <>{render(query.data)}</>;
  if (query.error) return <p className="text-sm text-red-600">{query.error.message}</p>;
  return <p className="text-sm text-slate-500">불러오는 중…</p>;
}

export function DashboardView() {
  const [period, setPeriod] = useState<PeriodKey>('24h');
  // 조회 시점마다 기간을 다시 계산한다. 차트 x축도 같은 기간을 쓴다.
  const [range, setRange] = useState(() => rangeOf('24h'));

  const select = (next: PeriodKey) => {
    setPeriod(next);
    setRange(rangeOf(next));
  };

  const summary = useApiQuery(`summary:${period}`, () => fetchSummary(rangeOf(period)));
  const timeseries = useApiQuery(
    `timeseries:${period}`,
    () => {
      const current = rangeOf(period);
      setRange(current);
      return fetchTimeseries(current);
    },
    { pollMs: TIMESERIES_POLL_MS },
  );
  const cost = useApiQuery(`cost:${period}`, () => fetchCost(rangeOf(period)));
  const changes = useApiQuery(`changes:${period}`, () => fetchVersionChanges(rangeOf(period)));
  const routing = useApiQuery(`routing:${period}`, () => fetchRoutingDistribution(rangeOf(period)));
  const incidents = useApiQuery(`incidents:${period}`, () => fetchOpenIncidents(rangeOf(period)), {
    pollMs: TIMESERIES_POLL_MS,
  });

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">품질 관제 대시보드</h1>
          <p className="mt-1 text-sm text-slate-500">
            {PERIODS.find((p) => p.key === period)?.label} · 서비스 전체
          </p>
        </div>
        <div className="flex gap-2" role="group" aria-label="조회 기간">
          {PERIODS.map((p) => (
            <button
              key={p.key}
              type="button"
              onClick={() => select(p.key)}
              aria-pressed={period === p.key}
              className={`rounded-lg border px-3 py-1.5 text-sm ${
                period === p.key
                  ? 'border-blue-600 bg-blue-600 text-white'
                  : 'border-slate-300 bg-white text-slate-700 hover:bg-slate-100'
              }`}
            >
              {p.label}
            </button>
          ))}
        </div>
      </header>

      <Loadable query={summary} render={(d) => <SummaryCards summary={d} />} />

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
        <Panel
          title="품질 점수 시계열 (5분 창)"
          aside="회색 점: 판정 보류 · 빨간 점: 저하 판정 · 점선: 버전 변경"
          className="xl:col-span-2"
        >
          <Loadable
            query={timeseries}
            render={(d) =>
              d.points.length === 0 ? (
                <EmptyState>기간 내 집계된 품질 창이 없습니다.</EmptyState>
              ) : (
                <QualityChart data={d} range={range} />
              )
            }
          />
        </Panel>
        <Panel title="최근 버전 변경">
          <Loadable query={changes} render={(d) => <VersionChanges changes={d} />} />
        </Panel>
      </div>

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
        <Panel title="비용" aside="프롬프트 버전별" className="xl:col-span-2">
          <Loadable query={cost} render={(d) => <CostPanel cost={d} />} />
        </Panel>
        <Panel title="비용 · 지연 시계열">
          {/* ADR-008: 비용·지연 시계열은 Grafana 패널을 읽기 전용으로 임베드한다. */}
          <EmptyState>Grafana 패널 임베드 설정 후 표시됩니다.</EmptyState>
        </Panel>
      </div>

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
        <Panel title="2단계 라우팅 분포">
          <Loadable query={routing} render={(d) => <RoutingPanel distribution={d} />} />
        </Panel>
        <Panel title="최근 드리프트 알림" aside="열린 인시던트">
          <Loadable query={incidents} render={(d) => <RecentIncidents page={d} />} />
        </Panel>
        <Panel title="주입 실험">
          <EmptyState>주입 실험 조회 기능이 연결되면 표시됩니다.</EmptyState>
        </Panel>
      </div>
    </div>
  );
}
