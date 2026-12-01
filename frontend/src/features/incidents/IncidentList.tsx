import { EmptyState } from '@/components/Panel';
import { dateTime } from '@/lib/format';

import { StatusBadge } from './labels';
import type { IncidentListItem, Page } from './types';

/** 인시던트 목록 카드 — api.md 5.2. */
export function IncidentList({
  page,
  selectedId,
  onSelect,
  onPage,
}: {
  page: Page<IncidentListItem>;
  selectedId: string | null;
  onSelect: (incidentId: string) => void;
  onPage: (page: number) => void;
}) {
  if (page.content.length === 0) return <EmptyState>조건에 맞는 인시던트가 없습니다.</EmptyState>;
  return (
    <div className="space-y-3">
      <ul className="space-y-2">
        {page.content.map((i) => (
          <li key={i.incidentId}>
            <button
              type="button"
              onClick={() => onSelect(i.incidentId)}
              aria-current={i.incidentId === selectedId}
              className={`w-full rounded-lg border p-3 text-left ${
                i.incidentId === selectedId
                  ? 'border-blue-500 bg-blue-50'
                  : 'border-slate-200 bg-white hover:bg-slate-50'
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs text-slate-500">
                  {dateTime(i.detectedAt)} · {i.metric}
                </span>
                <StatusBadge status={i.status} />
              </div>
              <p className="mt-1 truncate text-sm text-slate-800">
                {i.top1Summary ?? '원인 후보 없음'}
              </p>
              {i.agentFallback && <p className="mt-1 text-xs text-amber-700">규칙 기반 결과</p>}
            </button>
          </li>
        ))}
      </ul>
      <div className="flex items-center justify-between text-sm text-slate-600">
        <button
          type="button"
          disabled={page.page === 0}
          onClick={() => onPage(page.page - 1)}
          className="rounded border border-slate-300 px-2 py-1 disabled:opacity-40"
        >
          이전
        </button>
        <span>
          {page.page + 1}쪽 · 총 {page.totalElements.toLocaleString()}건
        </span>
        <button
          type="button"
          disabled={!page.hasNext}
          onClick={() => onPage(page.page + 1)}
          className="rounded border border-slate-300 px-2 py-1 disabled:opacity-40"
        >
          다음
        </button>
      </div>
    </div>
  );
}
