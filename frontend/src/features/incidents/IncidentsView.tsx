'use client';

import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useState } from 'react';

import { EmptyState, Panel } from '@/components/Panel';
import { PERIODS } from '@/lib/period';
import { useApiQuery } from '@/lib/useApiQuery';

import { DEFAULT_FILTER, fetchIncidents, type IncidentFilter } from './data';
import { IncidentDetailView } from './IncidentDetailView';
import { IncidentList } from './IncidentList';
import { STATUS_OPTIONS } from './labels';
import type { IncidentStatus } from './types';

/** 인시던트 화면 — 왼쪽 목록, 오른쪽 상세. 선택한 인시던트는 `?id=`로 URL에 남긴다(Slack 링크). */
export function IncidentsView() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const selectedId = searchParams.get('id');
  const [filter, setFilter] = useState<IncidentFilter>(DEFAULT_FILTER);

  const list = useApiQuery(`incidents:${JSON.stringify(filter)}`, () => fetchIncidents(filter));

  const select = (incidentId: string) =>
    router.replace(`${pathname}?id=${encodeURIComponent(incidentId)}`, { scroll: false });

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-bold text-slate-900">인시던트</h1>
        <p className="mt-1 text-sm text-slate-500">
          품질 저하 — 원인 변경 후보와 에이전트 조사 과정
        </p>
      </header>
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,20rem)_minmax(0,1fr)]">
        <Panel title="인시던트 목록">
          <div className="flex gap-2">
            <select
              value={filter.period}
              onChange={(e) =>
                setFilter({
                  ...filter,
                  period: e.target.value as IncidentFilter['period'],
                  page: 0,
                })
              }
              aria-label="조회 기간"
              className="rounded-lg border border-slate-300 px-2 py-1.5 text-sm"
            >
              {PERIODS.map((p) => (
                <option key={p.key} value={p.key}>
                  {p.label}
                </option>
              ))}
            </select>
            <select
              value={filter.status}
              onChange={(e) =>
                setFilter({ ...filter, status: e.target.value as IncidentStatus | '', page: 0 })
              }
              aria-label="상태"
              className="rounded-lg border border-slate-300 px-2 py-1.5 text-sm"
            >
              {STATUS_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </div>
          <div className="mt-4">
            {list.data ? (
              <IncidentList
                page={list.data}
                selectedId={selectedId}
                onSelect={select}
                onPage={(page) => setFilter({ ...filter, page })}
              />
            ) : list.error ? (
              <p className="text-sm text-red-600">{list.error.message}</p>
            ) : (
              <p className="text-sm text-slate-500">불러오는 중…</p>
            )}
          </div>
        </Panel>
        <div>
          {selectedId ? (
            <IncidentDetailView incidentId={selectedId} onChanged={list.reload} />
          ) : (
            <EmptyState>목록에서 인시던트를 고르면 상세가 표시됩니다.</EmptyState>
          )}
        </div>
      </div>
    </div>
  );
}
