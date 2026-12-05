/** 트레이스 응답 타입 — api.md 3.2 · 3.3. 명세에 없는 필드는 넣지 않는다. */

export type RoutedReason = 'threshold' | 'sample' | 'none';
export type EvalLabel = 'SUPPORTED' | 'HALLUCINATED' | 'UNVERIFIABLE';

export interface Page<T> {
  content: T[];
  page: number;
  size: number;
  totalElements: number;
  hasNext: boolean;
}

export interface TraceListItem {
  traceId: string;
  startedAt: string;
  questionPreview: string;
  answerPreview: string | null;
  stage1Score: number | null;
  stage2Score: number | null;
  label: EvalLabel | null;
  routedReason: RoutedReason;
  costUsd: number;
  latencyMs: number;
  versions: { prompt: string | null; model: string | null; retrieval: string | null } | null;
}

export interface HighlightSpan {
  start: number;
  end: number;
  text: string;
}

export interface TraceEvaluation {
  stage: 1 | 2;
  evaluatorKey: string;
  score: number;
  label: EvalLabel | null;
  routedReason: RoutedReason;
  reason: string | null;
  spans: HighlightSpan[] | null;
  costUsd: number;
}

export interface TraceSpan {
  name: string;
  kind: string;
  startedAt: string;
  endedAt: string;
  durationMs: number;
}

export interface VersionRef {
  id: number;
  name: string;
}

export interface TraceDetail {
  traceId: string;
  question: string;
  answer: string | null;
  contexts: { docId: string | null; score: number | null; text: string | null }[] | null;
  status: 'OK' | 'ERROR';
  evaluations: TraceEvaluation[];
  spans: TraceSpan[] | null;
  versions: {
    prompt: VersionRef | null;
    model: VersionRef | null;
    retrieval: VersionRef | null;
  } | null;
  usage: { inputTokens: number; outputTokens: number };
  costUsd: number;
  latencyMs: number;
  injectionRunId: string | null;
  truncated: { question: boolean; answer: boolean; contexts: boolean };
}
