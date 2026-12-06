import { api } from '@/lib/api';

import type { CompareKind, Page, VersionItem, VersionCompare } from './types';

export const KIND_OPTIONS: { value: CompareKind; label: string }[] = [
  { value: 'prompt', label: '프롬프트' },
  { value: 'model', label: '모델' },
  { value: 'retrieval', label: '검색 설정' },
];

/** 선택 목록용 — 최신 생성순 한 페이지(최대 100건, api.md 0.1). */
export function fetchVersions(kind: CompareKind): Promise<Page<VersionItem>> {
  return api.get<Page<VersionItem>>('/versions', { kind, page: 0, size: 100 });
}

/** `from`·`to`를 생략해 전체 기간으로 비교한다(api.md 4.4). */
export function fetchCompare(
  kind: CompareKind,
  versionIdA: number,
  versionIdB: number,
): Promise<VersionCompare> {
  return api.get<VersionCompare>('/versions/compare', { kind, versionIdA, versionIdB });
}
