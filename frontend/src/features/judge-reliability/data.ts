import { api } from '@/lib/api';

import type { JudgeReliability } from './types';

/** 채점자 신뢰도 최신 회차(api.md 8.2). 결과가 없으면 404가 아니라 `sampleCount: 0`이다. */
export function getJudgeReliability(): Promise<JudgeReliability> {
  return api.get<JudgeReliability>('/experiments/judge-reliability');
}
