/** 인시던트 응답 타입 — api.md 5.2 · 5.3 · 5.4. 명세에 없는 필드는 넣지 않는다. */

import type { VersionChange } from '@/features/dashboard/types';
import type { Page } from '@/features/traces/types';

export type { Page, VersionChange };

export type IncidentStatus = 'OPEN' | 'INVESTIGATING' | 'RESOLVED' | 'DISMISSED';

export type FallbackReason =
  | 'max_calls'
  | 'max_tokens'
  | 'budget'
  | 'invalid_conclusion'
  | 'llm_error'
  | 'agent_unavailable'
  | 'timeout';

export interface IncidentListItem {
  incidentId: string;
  metric: string;
  detectorName: string;
  status: IncidentStatus;
  detectedAt: string;
  estimatedStartAt: string | null;
  resolvedAt: string | null;
  top1Summary: string | null;
  agentFallback: boolean;
}

export interface TimelinePoint {
  windowStart: string;
  value: number | null;
  sampleCount: number;
  isDrift: boolean;
}

export interface CauseCandidate {
  rank: number;
  changeId: number;
  label: string;
  confidence: number | null;
  evidence: string;
  evidenceTraceIds: string[];
}

export interface InvestigationStep {
  stepNo: number;
  toolName: string;
  toolArgs: Record<string, unknown>;
  resultSummary: Record<string, unknown> | null;
  errorMessage: string | null;
  usage: { inputTokens: number | null; outputTokens: number | null };
}

export interface IncidentNotification {
  channel: string;
  status: 'PENDING' | 'SENT' | 'FAILED';
  sentAt: string | null;
}

export interface IncidentDetail extends IncidentListItem {
  timeline: TimelinePoint[];
  changes: VersionChange[];
  causeCandidates: CauseCandidate[];
  agentSummary: string | null;
  fallbackReason: FallbackReason | null;
  investigation: InvestigationStep[];
  notifications: IncidentNotification[] | null;
}

export interface DismissResult {
  incidentId: string;
  status: 'DISMISSED';
  resolvedAt: string;
}
