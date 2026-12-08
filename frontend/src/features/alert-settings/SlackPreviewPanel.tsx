'use client';

import { useState } from 'react';

import { EmptyState } from '@/components/Panel';
import { ApiError } from '@/lib/api';
import { useSessionRedirect } from '@/lib/useSessionRedirect';

import { previewMessage } from './data';
import type { SlackPreview } from './types';

/** 실제 발송과 같은 렌더링 결과 — api.md 7.3. 외부 호출은 없다. */
export function SlackPreviewPanel() {
  const [preview, setPreview] = useState<SlackPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const redirectIfSessionError = useSessionRedirect();

  async function load() {
    setBusy(true);
    setError(null);
    try {
      setPreview(await previewMessage());
    } catch (err: unknown) {
      if (redirectIfSessionError(err)) return;
      setError(err instanceof ApiError ? err.message : '미리보기를 만들지 못했습니다.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-3">
      <button
        type="button"
        onClick={load}
        disabled={busy}
        className="rounded-lg border border-blue-600 px-3 py-1.5 text-sm text-blue-700 disabled:opacity-60"
      >
        미리보기 만들기
      </button>
      {error && <p className="text-sm text-red-600">{error}</p>}
      {!preview && !error && (
        <EmptyState>가장 최근 인시던트로 발송될 메시지를 만듭니다.</EmptyState>
      )}
      {preview && (
        <div className="rounded-lg border border-slate-200 p-4">
          {preview.sample && (
            <p className="mb-2 text-xs text-amber-700">인시던트가 없어 예시 값으로 만들었습니다.</p>
          )}
          <p className="font-semibold text-red-700">{preview.title}</p>
          <div className="mt-2 space-y-1 border-l-4 border-red-600 pl-3 text-sm text-slate-700">
            <p>{preview.summary}</p>
            {preview.causeCandidate && (
              <p>
                <span className="font-medium">원인 후보 1순위</span> {preview.causeCandidate}
              </p>
            )}
            {preview.evidence && <p className="text-slate-500">근거: {preview.evidence}</p>}
          </div>
          <p className="mt-3 break-all text-xs text-blue-700">{preview.consoleUrl}</p>
          <details className="mt-3 text-xs text-slate-500">
            <summary>Slack 원문</summary>
            <pre className="mt-1 whitespace-pre-wrap rounded bg-slate-50 p-2">
              {preview.rendered}
            </pre>
          </details>
        </div>
      )}
    </div>
  );
}
