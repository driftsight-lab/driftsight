'use client';

import { EmptyState } from '@/components/Panel';
import { useApiQuery } from '@/lib/useApiQuery';

import { fetchTrace } from './data';
import { TraceDetailView } from './TraceDetailView';

/** 선택한 트레이스의 상세를 불러온다. 없는 ID면 404 메시지를 보여 준다(api.md 3.3). */
export function TraceDetailPanel({ traceId }: { traceId: string | null }) {
  const detail = useApiQuery(`trace:${traceId ?? ''}`, () => fetchTrace(traceId ?? ''), {
    enabled: traceId !== null,
  });

  if (traceId === null) return <EmptyState>목록에서 요청을 고르세요.</EmptyState>;
  // 다른 요청을 고르면 이전 결과·오류 대신 로딩 표시를 먼저 보여 준다.
  if (detail.loading) return <p className="text-sm text-slate-500">불러오는 중…</p>;
  if (detail.error) return <p className="text-sm text-red-600">{detail.error.message}</p>;
  if (!detail.data) return null;
  return <TraceDetailView trace={detail.data} />;
}
