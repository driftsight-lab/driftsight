'use client';

import { useState } from 'react';

import { ApiError } from '@/lib/api';
import { useSessionRedirect } from '@/lib/useSessionRedirect';

import { dismissIncident } from './data';

/** 열린 인시던트를 오탐으로 종료한다 — api.md 5.4. 이미 닫혔으면 서버가 409를 돌려준다. */
export function DismissForm({ incidentId, onDone }: { incidentId: string; onDone: () => void }) {
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const redirectIfSessionError = useSessionRedirect();

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      await dismissIncident(incidentId, note);
      setOpen(false);
      onDone();
    } catch (err: unknown) {
      if (redirectIfSessionError(err)) return;
      setError(err instanceof ApiError ? err.message : '처리하지 못했습니다.');
      if (err instanceof ApiError && err.status === 409) onDone();
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-700 hover:bg-slate-100"
      >
        오탐으로 종료
      </button>
    );
  }
  return (
    <div className="flex flex-wrap items-center gap-2">
      <input
        value={note}
        onChange={(e) => setNote(e.target.value)}
        maxLength={500}
        placeholder="사유 (선택)"
        aria-label="오탐 종료 사유"
        className="w-56 rounded-lg border border-slate-300 px-2 py-1.5 text-sm"
      />
      <button
        type="button"
        onClick={submit}
        disabled={busy}
        className="rounded-lg bg-slate-800 px-3 py-1.5 text-sm text-white disabled:opacity-60"
      >
        종료
      </button>
      <button
        type="button"
        onClick={() => setOpen(false)}
        disabled={busy}
        className="px-2 py-1.5 text-sm text-slate-500"
      >
        취소
      </button>
      {error && <p className="w-full text-sm text-red-600">{error}</p>}
    </div>
  );
}
