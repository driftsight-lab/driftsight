'use client';

import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useState } from 'react';

import { Panel } from '@/components/Panel';
import { useApiQuery } from '@/lib/useApiQuery';

import { DEFAULT_FILTER, fetchTraces, type TraceFilter } from './data';
import { TraceDetailPanel } from './TraceDetailPanel';
import { TraceFilters } from './TraceFilters';
import { TraceList } from './TraceList';

/** 요청 트레이스 화면 — 왼쪽 목록, 오른쪽 상세. 선택한 요청은 `?id=`로 URL에 남긴다. */
export function TracesView() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const selectedId = searchParams.get('id');
  const [filter, setFilter] = useState<TraceFilter>(DEFAULT_FILTER);

  const list = useApiQuery(`traces:${JSON.stringify(filter)}`, () => fetchTraces(filter));

  const select = (traceId: string) =>
    router.replace(`${pathname}?id=${encodeURIComponent(traceId)}`, { scroll: false });

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-bold text-slate-900">요청 트레이스</h1>
        <p className="mt-1 text-sm text-slate-500">
          질문·검색 문맥·응답과 1·2단계 검사 결과를 한 화면에서 확인
        </p>
      </header>
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
        <Panel title="요청 목록">
          <TraceFilters filter={filter} onChange={setFilter} />
          <div className="mt-4">
            {list.data ? (
              <TraceList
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
        <Panel title="요청 상세">
          <TraceDetailPanel traceId={selectedId} />
        </Panel>
      </div>
    </div>
  );
}
