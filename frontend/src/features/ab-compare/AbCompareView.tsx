'use client';

import { useState } from 'react';

import { EmptyState, Panel } from '@/components/Panel';
import { dateTime } from '@/lib/format';
import { useApiQuery } from '@/lib/useApiQuery';

import { fetchCompare, fetchVersions, KIND_OPTIONS } from './data';
import { MetricsTable } from './MetricsTable';
import { ScoreHistogram } from './ScoreHistogram';
import type { CompareKind, VersionItem } from './types';

// 차트 색은 globals.css의 CSS 변수(디자인 토큰)를 쓴다.
// B를 빨간색으로 칠하면 "나빠졌다"로 읽히므로 중립색을 쓴다(api.md 4.4 프론트 계약).
const COLOR_A = 'var(--chart-line)';
const COLOR_B = 'var(--chart-change)';

interface Selection {
  kind: CompareKind;
  a: number;
  b: number;
}

function optionLabel(v: VersionItem): string {
  return `${v.name} · ${dateTime(v.createdAt)}`;
}

function VersionSelect({
  label,
  value,
  versions,
  onChange,
}: {
  label: string;
  value: number | null;
  versions: VersionItem[];
  onChange: (id: number) => void;
}) {
  return (
    <label className="flex min-w-0 flex-1 flex-col gap-1 text-xs font-medium text-slate-600">
      {label}
      <select
        value={value ?? ''}
        onChange={(e) => onChange(Number(e.target.value))}
        className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
      >
        {versions.map((v) => (
          <option key={v.versionId} value={v.versionId}>
            {optionLabel(v)}
          </option>
        ))}
      </select>
    </label>
  );
}

/** 버전별 A/B 비교 화면 — docs/ui/03-ab-compare.png, api.md 4.2·4.4. */
export function AbCompareView() {
  const [kind, setKind] = useState<CompareKind>('prompt');
  const [pickA, setPickA] = useState<number | null>(null);
  const [pickB, setPickB] = useState<number | null>(null);
  const [submitted, setSubmitted] = useState<Selection | null>(null);

  const versions = useApiQuery(`versions:${kind}`, () => fetchVersions(kind));
  // 조회 훅은 key가 바뀌어도 이전 목록을 남긴다 — 종류를 바꾼 직후 이전 종류 버전을 고르지 않게 거른다
  const list = (versions.data?.content ?? []).filter((v) => v.kind === kind);
  // 고르기 전에는 직전 버전(A)과 최신 버전(B)을 기본으로 둔다. 목록은 최신 생성순이다.
  const idA = pickA ?? list[1]?.versionId ?? null;
  const idB = pickB ?? list[0]?.versionId ?? null;

  const compare = useApiQuery(
    `compare:${JSON.stringify(submitted)}`,
    () => (submitted ? fetchCompare(submitted.kind, submitted.a, submitted.b) : Promise.reject()),
    { enabled: submitted !== null },
  );

  const changeKind = (next: CompareKind) => {
    setKind(next);
    setPickA(null);
    setPickB(null);
    setSubmitted(null);
  };

  const canCompare = idA !== null && idB !== null && idA !== idB;
  const result = submitted ? compare.data : null;
  const yMax = result ? Math.max(1, ...result.a.scoreHistogram, ...result.b.scoreHistogram) : 1;

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-bold text-slate-900">버전별 A/B 품질 비교</h1>
        <p className="mt-1 text-sm text-slate-500">같은 종류의 두 버전을 같은 기준으로 비교</p>
      </header>

      <Panel title="비교할 버전">
        <div className="flex flex-wrap items-end gap-4">
          <label className="flex flex-col gap-1 text-xs font-medium text-slate-600">
            버전 종류
            <select
              value={kind}
              onChange={(e) => changeKind(e.target.value as CompareKind)}
              className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
            >
              {KIND_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </label>
          {list.length >= 2 && (
            <>
              <VersionSelect label="버전 A" value={idA} versions={list} onChange={setPickA} />
              <span className="pb-2 text-sm font-semibold text-slate-400">vs</span>
              <VersionSelect label="버전 B" value={idB} versions={list} onChange={setPickB} />
              <button
                type="button"
                disabled={!canCompare}
                onClick={() =>
                  idA !== null && idB !== null && setSubmitted({ kind, a: idA, b: idB })
                }
                className="rounded-lg bg-blue-600 px-5 py-2 text-sm font-semibold text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
              >
                비교하기
              </button>
            </>
          )}
        </div>
        {versions.loading && (
          <p className="mt-3 text-sm text-slate-500">버전 목록을 불러오는 중…</p>
        )}
        {versions.error && <p className="mt-3 text-sm text-red-600">{versions.error.message}</p>}
        {versions.data && !versions.loading && !versions.error && list.length < 2 && (
          <p className="mt-3 text-sm text-slate-500">
            비교하려면 이 종류의 버전이 2개 이상 있어야 합니다.
          </p>
        )}
        {list.length >= 2 && idA === idB && (
          <p className="mt-3 text-sm text-amber-600">서로 다른 두 버전을 고르세요.</p>
        )}
      </Panel>

      {!submitted && <EmptyState>두 버전을 고르고 [비교하기]를 누르세요.</EmptyState>}
      {submitted && compare.loading && <p className="text-sm text-slate-500">비교하는 중…</p>}
      {submitted && compare.error && (
        <p className="text-sm text-red-600">{compare.error.message}</p>
      )}

      {result && !compare.loading && !compare.error && (
        <>
          <p className="text-xs text-slate-500">
            <span className="rounded bg-slate-200 px-2 py-0.5 text-slate-700">전체 기간 비교</span>
            <span className="ml-2">두 버전이 연결된 모든 트레이스를 대상으로 합니다.</span>
          </p>
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <ScoreHistogram label="A" side={result.a} color={COLOR_A} yMax={yMax} />
            <ScoreHistogram label="B" side={result.b} color={COLOR_B} yMax={yMax} />
          </div>
          <Panel title="지표 비교">
            <MetricsTable a={result.a} b={result.b} significance={result.significance} />
          </Panel>
        </>
      )}
    </div>
  );
}
