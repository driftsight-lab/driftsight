import { EmptyState } from '@/components/Panel';
import { dateTime } from '@/lib/format';

import type { VersionChange } from './types';

const SOURCE_LABEL: Record<VersionChange['source'], string> = {
  deploy: '배포',
  injection: '주입',
  console: '콘솔',
};

const MAX_ROWS = 8;

/** 기간 내 버전 변경 이력(최신순) — api.md 4.3. */
export function VersionChanges({ changes }: { changes: VersionChange[] }) {
  if (changes.length === 0) return <EmptyState>기간 내 버전 변경이 없습니다.</EmptyState>;
  return (
    <ul className="divide-y divide-slate-100 text-sm">
      {changes.slice(0, MAX_ROWS).map((c) => (
        <li key={c.changeId} className="flex items-center gap-3 py-2">
          <span className="w-24 shrink-0 whitespace-nowrap text-slate-500">
            {dateTime(c.changedAt)}
          </span>
          <span className="shrink-0 whitespace-nowrap rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-600">
            {SOURCE_LABEL[c.source]}
          </span>
          <span className="truncate text-slate-800">
            {c.kind}: {c.fromVersion ? `${c.fromVersion.name} → ` : ''}
            {c.toVersion.name}
          </span>
        </li>
      ))}
    </ul>
  );
}
