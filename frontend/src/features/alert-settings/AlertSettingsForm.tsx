'use client';

import { useState } from 'react';

import { ApiError } from '@/lib/api';
import { dateTime } from '@/lib/format';
import { useSessionRedirect } from '@/lib/useSessionRedirect';

import { saveSettings } from './data';
import {
  COOLDOWN_MAX,
  COOLDOWN_MIN,
  type NotificationSettings,
  type NotificationSettingsInput,
} from './types';

/** 빈 칸은 `null`(저장 안 함), 숫자가 아니면 `NaN`으로 두고 저장 전에 막는다. */
function toNumber(text: string): number | null {
  return text.trim() === '' ? null : Number(text);
}

function invalidReason(input: NotificationSettingsInput): string | null {
  const { scoreThreshold: score, costThresholdUsd: cost, cooldownMinutes: cooldown } = input;
  if (score !== null && !(score >= 0 && score <= 1)) return '품질 점수 하한은 0~1 사이여야 합니다.';
  if (cost !== null && !(cost >= 0)) return '일일 비용 상한은 0 이상이어야 합니다.';
  if (!Number.isInteger(cooldown) || cooldown < COOLDOWN_MIN || cooldown > COOLDOWN_MAX) {
    return `쿨다운은 ${COOLDOWN_MIN}~${COOLDOWN_MAX}분 정수여야 합니다.`;
  }
  return null;
}

/**
 * 알림 규칙 저장 — api.md 7.2. 목업의 규칙 4종 중 명세에 있는 필드만 저장한다(docs/ui/README.md U-4).
 * Drift Monitor는 `enabled`·`cooldownMinutes`를 쓰고, 두 임계값은 저장만 한다(policies.md 3.6).
 */
export function AlertSettingsForm({
  settings,
  onSaved,
}: {
  settings: NotificationSettings;
  onSaved: (next: NotificationSettings) => void;
}) {
  const [enabled, setEnabled] = useState(settings.enabled);
  const [score, setScore] = useState(settings.scoreThreshold?.toString() ?? '');
  const [cost, setCost] = useState(settings.costThresholdUsd?.toString() ?? '');
  const [cooldown, setCooldown] = useState(settings.cooldownMinutes.toString());
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const redirectIfSessionError = useSessionRedirect();

  async function submit() {
    const input: NotificationSettingsInput = {
      channel: 'slack',
      enabled,
      scoreThreshold: toNumber(score),
      costThresholdUsd: toNumber(cost),
      cooldownMinutes: Number(cooldown),
    };
    const reason = invalidReason(input);
    if (reason) {
      setMessage({ ok: false, text: reason });
      return;
    }
    setBusy(true);
    setMessage(null);
    try {
      const saved = await saveSettings(input);
      onSaved(saved);
      setMessage({ ok: true, text: '저장했습니다.' });
    } catch (err: unknown) {
      if (redirectIfSessionError(err)) return;
      setMessage({
        ok: false,
        text: err instanceof ApiError ? err.message : '저장하지 못했습니다.',
      });
    } finally {
      setBusy(false);
    }
  }

  const field = 'w-28 rounded-lg border border-slate-300 px-2 py-1.5 text-right text-sm';
  return (
    <div className="space-y-4">
      <label className="flex items-center justify-between rounded-lg border border-slate-200 p-4">
        <span>
          <span className="block font-medium text-slate-900">품질 드리프트 알림</span>
          <span className="text-xs text-slate-500">
            끄면 인시던트는 만들어지지만 Slack으로 보내지 않습니다.
          </span>
        </span>
        <input
          type="checkbox"
          checked={enabled}
          onChange={(e) => setEnabled(e.target.checked)}
          className="h-5 w-5 accent-blue-600"
          aria-label="품질 드리프트 알림 사용"
        />
      </label>

      <div className="flex items-center justify-between rounded-lg border border-slate-200 p-4">
        <span>
          <span className="block font-medium text-slate-900">같은 지표 재알림 간격</span>
          <span className="text-xs text-slate-500">
            {COOLDOWN_MIN}~{COOLDOWN_MAX}분. 드리프트 판정 창보다 짧게 둘 수 없습니다.
          </span>
        </span>
        <span className="flex items-center gap-2 text-sm">
          <input
            inputMode="numeric"
            value={cooldown}
            onChange={(e) => setCooldown(e.target.value)}
            className={field}
            aria-label="쿨다운(분)"
          />
          분
        </span>
      </div>

      <div className="flex items-center justify-between rounded-lg border border-slate-200 p-4">
        <span>
          <span className="block font-medium text-slate-900">품질 점수 하한</span>
          <span className="text-xs text-slate-500">
            저장만 합니다. 판정은 드리프트 판정기가 합니다.
          </span>
        </span>
        <input
          inputMode="decimal"
          value={score}
          onChange={(e) => setScore(e.target.value)}
          placeholder="미설정"
          className={field}
          aria-label="품질 점수 하한"
        />
      </div>

      <div className="flex items-center justify-between rounded-lg border border-slate-200 p-4">
        <span>
          <span className="block font-medium text-slate-900">일일 비용 상한 (USD)</span>
          <span className="text-xs text-slate-500">
            저장만 합니다. 비용 알림 규칙은 아직 없습니다.
          </span>
        </span>
        <input
          inputMode="decimal"
          value={cost}
          onChange={(e) => setCost(e.target.value)}
          placeholder="미설정"
          className={field}
          aria-label="일일 비용 상한"
        />
      </div>

      <div className="rounded-lg border border-slate-200 p-4 text-sm">
        <span className="rounded-full bg-emerald-50 px-3 py-1 font-medium text-emerald-700">
          Slack
        </span>
        <p className="mt-2 text-xs text-slate-500">
          {settings.webhookConfigured ? '웹훅 설정됨' : '웹훅 미설정 — 알림이 발송되지 않습니다.'}
          {settings.changedAt &&
            ` · 마지막 변경 ${dateTime(settings.changedAt)} (${settings.changedBy ?? '-'})`}
        </p>
      </div>

      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={submit}
          disabled={busy}
          className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white disabled:opacity-60"
        >
          저장
        </button>
        {message && (
          <p className={`text-sm ${message.ok ? 'text-emerald-700' : 'text-red-600'}`}>
            {message.text}
          </p>
        )}
      </div>
    </div>
  );
}
