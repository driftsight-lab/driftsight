'use client';

import { EmptyState, Panel } from '@/components/Panel';
import { dateTime } from '@/lib/format';
import { useApiQuery } from '@/lib/useApiQuery';

import { CauseCandidates } from './CauseCandidates';
import { fetchIncident } from './data';
import { DismissForm } from './DismissForm';
import { IncidentTimeline } from './IncidentTimeline';
import { InvestigationSteps } from './InvestigationSteps';
import { isOpen, StatusBadge } from './labels';

// 조사 결론 저장·자동 종료를 화면에 반영하려고 주기적으로 다시 불러온다.
const INVESTIGATING_POLL_MS = 10_000;

const NOTIFY_STATUS: Record<string, string> = { PENDING: '발송 중', SENT: '발송', FAILED: '실패' };

/** 인시던트 상세 — 타임라인·원인 후보·조사 과정(api.md 5.3, docs/ui/04-incident.png). */
export function IncidentDetailView({
  incidentId,
  onChanged,
}: {
  incidentId: string;
  onChanged: () => void;
}) {
  const detail = useApiQuery(`incident:${incidentId}`, () => fetchIncident(incidentId), {
    pollMs: INVESTIGATING_POLL_MS,
  });

  if (!detail.data) {
    if (detail.error) return <p className="text-sm text-red-600">{detail.error.message}</p>;
    return <p className="text-sm text-slate-500">불러오는 중…</p>;
  }
  const incident = detail.data;
  const open = isOpen(incident.status);
  const investigating = incident.status === 'INVESTIGATING' || incident.status === 'OPEN';

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-lg font-bold text-slate-900">
              {incident.metric} 저하 · {incident.detectorName}
            </h2>
            <StatusBadge status={incident.status} />
          </div>
          <p className="mt-1 text-sm text-slate-500">
            감지 {dateTime(incident.detectedAt)}
            {incident.estimatedStartAt && ` · 하락 시작 ${dateTime(incident.estimatedStartAt)}`}
            {incident.resolvedAt && ` · 종료 ${dateTime(incident.resolvedAt)}`}
          </p>
          {incident.notifications && incident.notifications.length > 0 && (
            <p className="mt-1 text-xs text-slate-500">
              알림:{' '}
              {incident.notifications
                .map((n) => `${n.channel} ${NOTIFY_STATUS[n.status] ?? n.status}`)
                .join(', ')}
            </p>
          )}
        </div>
        {open && (
          <DismissForm
            incidentId={incident.incidentId}
            onDone={() => {
              detail.reload();
              onChanged();
            }}
          />
        )}
      </div>

      <Panel title="품질 타임라인과 변경 이력" aside="빨간 실선: 하락 시작 · 점선: 버전 변경">
        {incident.timeline.length === 0 ? (
          <EmptyState>구간 안에 집계된 품질 창이 없습니다.</EmptyState>
        ) : (
          <IncidentTimeline incident={incident} />
        )}
      </Panel>

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
        <Panel title="원인 변경 후보 (순위 순)">
          <CauseCandidates
            candidates={incident.causeCandidates}
            fallbackReason={incident.fallbackReason}
            investigating={investigating}
          />
        </Panel>
        <Panel title="에이전트 조사 과정 (조회 전용)">
          <InvestigationSteps
            steps={incident.investigation}
            summary={incident.agentSummary}
            fallbackReason={incident.fallbackReason}
            investigating={investigating}
          />
        </Panel>
      </div>
    </div>
  );
}
