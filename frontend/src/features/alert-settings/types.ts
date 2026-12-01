// docs/specs/api.md > 7.2 설정 저장 · 7.3 Slack 메시지 미리보기

export interface NotificationSettings {
  channel: 'slack';
  enabled: boolean;
  scoreThreshold: number | null;
  costThresholdUsd: number | null;
  cooldownMinutes: number;
  webhookConfigured: boolean;
  versionId: number | null;
  changedAt: string | null;
  changedBy: string | null;
}

/** PUT 요청 바디 — 저장 이력 정보(`versionId` 등)는 보내지 않는다. */
export type NotificationSettingsInput = Pick<
  NotificationSettings,
  'channel' | 'enabled' | 'scoreThreshold' | 'costThresholdUsd' | 'cooldownMinutes'
>;

export interface SlackPreview {
  title: string;
  summary: string;
  causeCandidate: string | null;
  evidence: string | null;
  consoleUrl: string;
  rendered: string;
  sample: boolean;
}

/** api.md 7.2 — 쿨다운 5~1440분(쿨다운 ≥ 판정 창, policies.md 2.2). */
export const COOLDOWN_MIN = 5;
export const COOLDOWN_MAX = 1440;
