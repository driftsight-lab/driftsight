import { api } from '@/lib/api';

import type { NotificationSettings, NotificationSettingsInput, SlackPreview } from './types';

export function getSettings(): Promise<NotificationSettings> {
  return api.get<NotificationSettings>('/notification-settings');
}

export function saveSettings(input: NotificationSettingsInput): Promise<NotificationSettings> {
  return api.put<NotificationSettings>('/notification-settings', input);
}

/** 서버 내부 렌더링만 한다 — 실제 발송 없음, 사용자당 20회/분(api.md 7.3). */
export function previewMessage(): Promise<SlackPreview> {
  return api.post<SlackPreview>('/notification-settings/preview');
}
