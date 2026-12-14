import { type PeriodKey, PERIODS } from '@/lib/period';

const SELECT_CLASS = 'rounded-lg border border-slate-300 bg-white px-2 py-1 text-sm text-slate-700';

/** 조회 기간 드롭다운 — 대시보드·트레이스·인시던트 화면이 같이 쓴다. */
export function PeriodSelect({
  value,
  onChange,
}: {
  value: PeriodKey;
  onChange: (next: PeriodKey) => void;
}) {
  return (
    <select
      aria-label="조회 기간"
      value={value}
      onChange={(e) => {
        // 선택지 목록에서 다시 찾아 타입을 좁힌다(형변환 없이).
        const next = PERIODS.find((p) => p.key === e.target.value);
        if (next) onChange(next.key);
      }}
      className={SELECT_CLASS}
    >
      {PERIODS.map((p) => (
        <option key={p.key} value={p.key}>
          {p.label}
        </option>
      ))}
    </select>
  );
}
