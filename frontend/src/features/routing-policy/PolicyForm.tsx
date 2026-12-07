'use client';

import { useState } from 'react';

import { ApiError } from '@/lib/api';
import { percent, score } from '@/lib/format';

import { applyPolicy, sameValue, type SimulationAxes } from './data';
import type { RoutingPolicy } from './types';

function indexOf(values: number[], value: number): number {
  const i = values.findIndex((v) => sameValue(v, value));
  return i < 0 ? 0 : i;
}

function GridSlider({
  label,
  values,
  value,
  format,
  hint,
  onChange,
}: {
  label: string;
  values: number[];
  value: number;
  format: (v: number) => string;
  hint: string;
  onChange: (v: number) => void;
}) {
  const index = indexOf(values, value);
  return (
    <label className="block">
      <span className="flex items-baseline justify-between">
        <span className="text-sm font-semibold text-slate-900">{label}</span>
        <span className="text-lg font-semibold text-blue-600">{format(value)}</span>
      </span>
      {/* 격자 값의 순번을 움직인다 — 조회한 grid에 있는 값만 고를 수 있다 */}
      <input
        type="range"
        min={0}
        max={values.length - 1}
        step={1}
        value={index}
        onChange={(e) => onChange(values[Number(e.target.value)] ?? value)}
        className="mt-2 w-full accent-blue-600"
      />
      <span className="flex justify-between text-xs text-slate-500">
        <span>{format(values[0] ?? 0)}</span>
        <span>{hint}</span>
        <span>{format(values[values.length - 1] ?? 0)}</span>
      </span>
    </label>
  );
}

const thresholdText = (v: number) => score(v);
const rateText = (v: number) => percent(v, v > 0 && v < 0.1 ? 1 : 0);

/**
 * 정책 설정과 적용 — api.md 6.3. 적용 전에 항상 화면 안 확인 단계를 거친다.
 * `r = 0`이면 누락률을 측정할 수 없다는 경고를 더한다(6.3 프론트 계약, policies.md 3.2).
 */
export function PolicyForm({
  current,
  axes,
  threshold,
  sampleRate,
  onThreshold,
  onSampleRate,
  onReset,
  onApplied,
}: {
  current: RoutingPolicy;
  axes: SimulationAxes;
  threshold: number;
  sampleRate: number;
  onThreshold: (v: number) => void;
  onSampleRate: (v: number) => void;
  onReset: () => void;
  onApplied: (next: RoutingPolicy) => void;
}) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

  function edit(apply: () => void) {
    apply();
    setConfirming(false);
    setMessage(null);
  }

  async function confirm() {
    setBusy(true);
    setMessage(null);
    try {
      const next = await applyPolicy({ threshold, sampleRate });
      // 내용이 같으면 새 이력을 만들지 않는다 — changedAt으로 구분한다(api.md 6.3)
      const recorded = next.changedAt !== current.changedAt;
      onApplied(next);
      setConfirming(false);
      setMessage(
        recorded
          ? { ok: true, text: '정책을 적용했습니다. 워커의 다음 배치부터 반영됩니다.' }
          : { ok: true, text: '현재 정책과 같은 값이라 변경 이력이 생기지 않았습니다.' },
      );
    } catch (err) {
      setMessage({
        ok: false,
        text: err instanceof ApiError ? err.message : '정책을 적용하지 못했습니다.',
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6">
      <GridSlider
        label="1단계 의심 임계값 (τ)"
        values={axes.thresholds}
        value={threshold}
        format={thresholdText}
        hint="낮을수록 더 많이 2단계로"
        onChange={(v) => edit(() => onThreshold(v))}
      />
      <GridSlider
        label="무작위 표본 비율 (r)"
        values={axes.sampleRates}
        value={sampleRate}
        format={rateText}
        hint="누락률 측정용 표본"
        onChange={(v) => edit(() => onSampleRate(v))}
      />

      {!confirming && (
        <div className="flex gap-3">
          <button
            type="button"
            onClick={() => {
              setConfirming(true);
              setMessage(null);
            }}
            className="rounded-lg bg-blue-600 px-5 py-2 text-sm font-semibold text-white hover:bg-blue-700"
          >
            정책 적용
          </button>
          <button
            type="button"
            onClick={() => edit(onReset)}
            className="rounded-lg border border-blue-600 px-5 py-2 text-sm font-semibold text-blue-600 hover:bg-blue-50"
          >
            초기화
          </button>
        </div>
      )}

      {confirming && (
        <div className="space-y-3 rounded-lg border border-slate-300 bg-slate-50 p-4 text-sm">
          <p className="font-semibold text-slate-900">이 정책을 적용할까요?</p>
          <table className="w-full">
            <thead>
              <tr className="text-left text-xs text-slate-500">
                <th className="font-medium" />
                <th className="font-medium">적용 전</th>
                <th className="font-medium">적용 후</th>
              </tr>
            </thead>
            <tbody className="text-slate-800">
              <tr>
                <td className="py-1 text-slate-600">의심 임계값 τ</td>
                <td>{thresholdText(current.threshold)}</td>
                <td className="font-semibold">{thresholdText(threshold)}</td>
              </tr>
              <tr>
                <td className="py-1 text-slate-600">표본 비율 r</td>
                <td>{rateText(current.sampleRate)}</td>
                <td className="font-semibold">{rateText(sampleRate)}</td>
              </tr>
            </tbody>
          </table>
          <p className="text-slate-600">
            변경 이력에 기록됩니다. 이후 품질 저하의 원인 후보에 포함되며, 워커의 다음 배치부터
            반영됩니다.
          </p>
          {sampleRate === 0 && (
            <p className="rounded-md border border-red-200 bg-red-50 px-3 py-2 font-semibold text-red-700">
              표본 비율이 0이면 누락률을 측정할 수 없게 됩니다. 실험 구간에서는 0보다 크게
              유지하세요.
            </p>
          )}
          <div className="flex gap-3">
            <button
              type="button"
              onClick={confirm}
              disabled={busy}
              className="rounded-lg bg-blue-600 px-5 py-2 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-60"
            >
              {busy ? '적용하는 중…' : '적용 확인'}
            </button>
            <button
              type="button"
              onClick={() => setConfirming(false)}
              disabled={busy}
              className="rounded-lg border border-slate-300 px-5 py-2 text-sm text-slate-700 hover:bg-white disabled:opacity-60"
            >
              취소
            </button>
          </div>
        </div>
      )}

      {message && (
        <p className={`text-sm ${message.ok ? 'text-emerald-700' : 'text-red-600'}`}>
          {message.text}
        </p>
      )}
    </div>
  );
}
