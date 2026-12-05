import Link from 'next/link';

import { EmptyState } from '@/components/Panel';
import { StatusBadge } from '@/features/incidents/labels';
import type { IncidentListItem, Page } from '@/features/incidents/types';
import { dateTime } from '@/lib/format';

/** 대시보드 최근 드리프트 알림 — 열린 인시던트(조사 중 포함) 최신순, api.md 5.2. */
export function RecentIncidents({ page }: { page: Page<IncidentListItem> }) {
  if (page.content.length === 0) return <EmptyState>열린 인시던트가 없습니다.</EmptyState>;
  return (
    <ul className="divide-y divide-slate-100 text-sm">
      {page.content.map((i) => (
        <li key={i.incidentId} className="py-2">
          <Link
            href={`/incidents?id=${encodeURIComponent(i.incidentId)}`}
            className="flex items-center gap-3 hover:underline"
          >
            <span className="w-24 shrink-0 whitespace-nowrap text-slate-500">
              {dateTime(i.detectedAt)}
            </span>
            <span className="truncate text-slate-800">{i.metric} 저하</span>
            <span className="ml-auto">
              <StatusBadge status={i.status} />
            </span>
          </Link>
        </li>
      ))}
    </ul>
  );
}
