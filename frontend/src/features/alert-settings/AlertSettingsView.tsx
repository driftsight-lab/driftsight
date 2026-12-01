'use client';

import { useState } from 'react';

import { Panel } from '@/components/Panel';
import { useApiQuery } from '@/lib/useApiQuery';

import { AlertSettingsForm } from './AlertSettingsForm';
import { getSettings } from './data';
import { SlackPreviewPanel } from './SlackPreviewPanel';
import type { NotificationSettings } from './types';

/** 알림 설정 화면 — docs/ui/07-alert-settings.png, api.md 7.1~7.3. */
export function AlertSettingsView() {
  const query = useApiQuery<NotificationSettings>('notification-settings', getSettings);
  const [saved, setSaved] = useState<NotificationSettings | null>(null);
  const settings = saved ?? query.data;

  return (
    <div className="space-y-4 p-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-900">알림 설정</h1>
        <p className="text-sm text-slate-500">
          품질 알림 사용 여부와 재알림 간격을 정하고, 발송될 Slack 메시지를 미리 봅니다.
        </p>
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Panel title="알림 규칙">
          {query.error && <p className="text-sm text-red-600">{query.error.message}</p>}
          {!settings && !query.error && <p className="text-sm text-slate-500">불러오는 중…</p>}
          {settings && (
            // 저장 후에도 폼을 다시 만들지 않는다 — 입력값과 저장 결과 문구를 유지한다
            <AlertSettingsForm settings={settings} onSaved={setSaved} />
          )}
        </Panel>
        <Panel title="Slack 메시지 미리보기">
          <SlackPreviewPanel />
        </Panel>
      </div>
    </div>
  );
}
