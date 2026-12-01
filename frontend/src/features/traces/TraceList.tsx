import { EmptyState } from '@/components/Panel';
import { dateTime, score } from '@/lib/format';

import { LabelBadge } from './labels';
import type { Page, TraceListItem } from './types';

/** 트레이스 목록 카드 — api.md 3.2. 1단계 점수는 높을수록 의심, 2단계 점수는 높을수록 좋음. */
export function TraceList({
  page,
  selectedId,
  onSelect,
  onPage,
}: {
  page: Page<TraceListItem>;
  selectedId: string | null;
  onSelect: (traceId: string) => void;
  onPage: (page: number) => void;
}) {
  if (page.content.length === 0) return <EmptyState>조건에 맞는 요청이 없습니다.</EmptyState>;
  return (
    <div className="space-y-3">
      <ul className="space-y-2">
        {page.content.map((t) => (
          <li key={t.traceId}>
            <button
              type="button"
              onClick={() => onSelect(t.traceId)}
              aria-current={t.traceId === selectedId}
              className={`w-full rounded-lg border p-3 text-left ${
                t.traceId === selectedId
                  ? 'border-blue-500 bg-blue-50'
                  : 'border-slate-200 bg-white hover:bg-slate-50'
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs text-slate-500">
                  {dateTime(t.startedAt)} · {t.versions?.prompt ?? '버전 없음'}
                </span>
                <LabelBadge label={t.label} />
              </div>
              <p className="mt-1 truncate text-sm text-slate-800">{t.questionPreview}</p>
              <p className="mt-1 text-xs text-slate-500">
                1단계 {score(t.stage1Score)} · 2단계 {score(t.stage2Score)}
              </p>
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
