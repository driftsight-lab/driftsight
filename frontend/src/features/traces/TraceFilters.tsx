'use client';

import { type FormEvent, useState } from 'react';

import { PERIODS } from '@/lib/period';

import type { TraceFilter } from './data';
import { ROUTED_TEXT } from './labels';
import type { RoutedReason } from './types';

const SELECT_CLASS = 'rounded-lg border border-slate-300 bg-white px-2 py-1 text-sm text-slate-700';

/** 목록 필터 — 기간·환각 의심만·라우팅 사유·검색어(api.md 3.2 요청 파라미터). */
export function TraceFilters({
  filter,
  onChange,
}: {
  filter: TraceFilter;
  onChange: (next: TraceFilter) => void;
}) {
  const [keyword, setKeyword] = useState(filter.keyword);
  const update = (patch: Partial<TraceFilter>) => onChange({ ...filter, ...patch, page: 0 });

  function onSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    update({ keyword });
  }

  const hallucinatedOnly = filter.label === 'HALLUCINATED';

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <select
          aria-label="조회 기간"
          value={filter.period}
          onChange={(e) => update({ period: e.target.value as TraceFilter['period'] })}
          className={SELECT_CLASS}
        >
          {PERIODS.map((p) => (
            <option key={p.key} value={p.key}>
              {p.label}
            </option>
          ))}
        </select>
        <select
          aria-label="라우팅 사유"
          value={filter.routedReason}
          onChange={(e) => update({ routedReason: e.target.value as RoutedReason | '' })}
          className={SELECT_CLASS}
        >
          <option value="">라우팅 전체</option>
          {(Object.keys(ROUTED_TEXT) as RoutedReason[]).map((r) => (
            <option key={r} value={r}>
              {ROUTED_TEXT[r]}
            </option>
          ))}
        </select>
        <button
          type="button"
          aria-pressed={hallucinatedOnly}
          onClick={() => update({ label: hallucinatedOnly ? '' : 'HALLUCINATED' })}
          className={`rounded-full px-3 py-1 text-sm ${
            hallucinatedOnly
              ? 'bg-blue-600 font-semibold text-white'
              : 'border border-slate-300 bg-white text-slate-700'
          }`}
        >
          환각 의심만
        </button>
      </div>
      <form onSubmit={onSearch} className="flex gap-2">
        <input
          type="search"
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
          placeholder="질문·응답 검색 (2자 이상)"
          className="min-w-0 flex-1 rounded-lg border border-slate-300 px-3 py-1 text-sm"
        />
        <button
          type="submit"
          className="rounded-lg border border-slate-300 bg-white px-3 py-1 text-sm hover:bg-slate-100"
        >
          검색
        </button>
      </form>
    </div>
  );
}
