"""과제 C·D 오프라인 평가용 DB 덤프 — 주입 실험 회차 데이터를 읽기 전용으로 JSONL에 내린다.

- 접속: 환경 변수 `EXPERIMENT_DB_DSN`(읽기 전용 계정). `postgresql+asyncpg://` 형식도 받는다.
  DSN·비밀번호는 파일과 로그에 남기지 않는다. 트랜잭션은 READ ONLY로 연다.
- 대상 회차: `injection_runs.mode='experiment'`이고 `status='COMPLETED'`인 회차(erd.md > injection_runs 비고).
- 트레이스 범위: 각 회차의 `[started_at − warmup_minutes, ended_at)`. 회차 직전 준비 트래픽
  (`injection_run_id`가 NULL)도 함께 내린다. 어느 회차의 준비 구간인지는 평가 단계가 정한다.
- 출력(`--out`, 기본은 설정의 `dump_dir`):
  `runs.jsonl` · `events.jsonl` · `traces.jsonl` · `evaluations.jsonl` · `version_changes.jsonl` ·
  `quality_windows.jsonl` · `embeddings.jsonl`(trace_pk·model_name·행 번호) + `embeddings.npy`
  (float32, 384차원) · `manifest.json`. 임베딩은 크기 때문에 JSONL 대신 npy로 둔다.
  과제 D용으로 `incidents.jsonl`(회차 범위 안에서 감지된 인시던트) · `agent_steps.jsonl`(그
  인시던트의 도구 호출 기록) · `versions.jsonl`(버전 이름·종류, 설정 전문 제외)도 내린다.

재현 명령 (model/ 에서):
    EXPERIMENT_DB_DSN=postgresql://driftsight_ro:<PASSWORD>@localhost:5433/driftsight \
    uv run python -m src.evaluate.drift_export --config configs/drift/c_offline.yaml
"""

from __future__ import annotations

import argparse
import json
import os
import re
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

import numpy as np
import yaml

DSN_ENV = "EXPERIMENT_DB_DSN"

# 대상 회차와 트레이스 범위. 읽기 전용 트랜잭션이라 임시 테이블 대신 CTE로 매번 붙인다.
_RUNS = """
WITH r AS (
    SELECT id, started_at, coalesce(ended_at, now()) AS ended_at
    FROM injection_runs
    WHERE mode = 'experiment' AND status = 'COMPLETED'
)
"""
_SCOPE = (
    _RUNS
    + """, t AS (
    SELECT tr.id
    FROM traces tr
    WHERE EXISTS (
        SELECT 1 FROM r
        WHERE tr.started_at >= r.started_at - make_interval(mins => %(warmup)s::int)
          AND tr.started_at < r.ended_at
    )
)
"""
)

QUERIES: dict[str, str] = {
    "runs": """
SELECT id, scenario_id, scenario_hash, seed, mode, status, started_at, ended_at
FROM injection_runs
WHERE mode = 'experiment' AND status = 'COMPLETED'
ORDER BY started_at
""",
    "events": """
SELECT e.id, e.run_id, e.planned_at, e.applied_at, e.change, e.is_decoy, e.version_change_id
FROM injection_events e
JOIN injection_runs r ON r.id = e.run_id
WHERE r.mode = 'experiment' AND r.status = 'COMPLETED'
ORDER BY e.run_id, e.planned_at
""",
    "traces": _SCOPE
    + """
SELECT tr.id, tr.started_at, tr.status, tr.injection_run_id
FROM traces tr JOIN t ON t.id = tr.id
ORDER BY tr.started_at, tr.id
""",
    "evaluations": _SCOPE
    + """
SELECT e.id, e.trace_pk, e.stage, e.evaluator_key, e.score, e.label, e.routed_reason, e.created_at
FROM evaluations e JOIN t ON t.id = e.trace_pk
ORDER BY e.trace_pk, e.stage, e.created_at, e.id
""",
    "version_changes": """
SELECT id, kind, from_version_id, to_version_id, source, actor, changed_at
FROM version_changes
ORDER BY changed_at, id
""",
    "quality_windows": _RUNS
    + """
SELECT qw.id, qw.metric, qw.detector_name, qw.window_start, qw.window_end, qw.window_size_sec,
       qw.sample_count, qw.mean_score, qw.hallucination_rate, qw.drift_score, qw.detector_config,
       qw.is_drift, qw.computed_at
FROM quality_windows qw
WHERE EXISTS (
    SELECT 1 FROM r
    WHERE qw.window_start >= r.started_at - make_interval(mins => %(warmup)s::int)
      AND qw.window_start < r.ended_at
)
ORDER BY qw.window_start, qw.metric, qw.detector_name
""",
    # 과제 D(#147): 인시던트·에이전트 조사 기록. 회차 범위 안에서 감지된 인시던트만
    "incidents": _RUNS
    + """
SELECT i.id, i.metric, i.detector_name, i.trigger_window_id, i.detected_at, i.estimated_start_at,
       i.status, i.agent_result, i.agent_fallback, i.top1_version_change_id, i.resolved_at,
       i.created_at, i.updated_at
FROM incidents i
WHERE EXISTS (
    SELECT 1 FROM r
    WHERE i.detected_at >= r.started_at - make_interval(mins => %(warmup)s::int)
      AND i.detected_at < r.ended_at
)
ORDER BY i.detected_at, i.id
""",
    "agent_steps": _RUNS
    + """
SELECT s.id, s.incident_id, s.step_no, s.tool_name, s.tool_args, s.tool_result, s.error_message,
       s.input_tokens, s.output_tokens, s.created_at
FROM agent_steps s
JOIN incidents i ON i.id = s.incident_id
WHERE EXISTS (
    SELECT 1 FROM r
    WHERE i.detected_at >= r.started_at - make_interval(mins => %(warmup)s::int)
      AND i.detected_at < r.ended_at
)
ORDER BY s.incident_id, s.step_no
""",
    "versions": """
SELECT id, kind, name, content_hash, source_path, created_at
FROM versions
ORDER BY id
""",
}

_EMBEDDINGS_COUNT = _SCOPE + "SELECT count(*) FROM embeddings em JOIN t ON t.id = em.trace_pk"
_EMBEDDINGS = (
    _SCOPE
    + """
SELECT em.trace_pk, em.model_name, em.vector::real[] AS vector
FROM embeddings em JOIN t ON t.id = em.trace_pk
ORDER BY em.trace_pk
"""
)


def normalize_dsn(dsn: str) -> str:
    """SQLAlchemy 드라이버 표기(`postgresql+asyncpg://`)를 libpq 형식으로 바꾼다."""
    return re.sub(r"^postgres(?:ql)?\+\w+://", "postgresql://", dsn.strip())


def read_dsn(environ: dict[str, str] | None = None) -> str:
    env = os.environ if environ is None else environ
    dsn = env.get(DSN_ENV, "").strip()
    if not dsn:
        raise SystemExit(f"{DSN_ENV} 환경 변수가 비어 있음 (읽기 전용 계정 DSN)")
    return normalize_dsn(dsn)


def jsonable(value: Any) -> Any:
    """DB 값 → JSON 값. 시각은 UTC ISO 8601, UUID는 문자열, NUMERIC은 float."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ValueError("timestamp must be timezone-aware")
        return value.astimezone(UTC).isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {k: jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [jsonable(v) for v in value]
    return value


def write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> int:
    count = 0
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps({k: jsonable(v) for k, v in row.items()}, ensure_ascii=False))
            f.write("\n")
            count += 1
    return count


def _stream(conn: Any, sql: str, params: dict[str, Any], name: str) -> Iterator[dict[str, Any]]:
    from psycopg.rows import dict_row

    # 이름 있는 커서 = 서버 쪽 커서. 큰 테이블을 한 번에 메모리에 올리지 않는다
    with conn.cursor(name=f"dump_{name}", row_factory=dict_row) as cur:
        cur.itersize = 5000
        cur.execute(sql, params)
        yield from cur


def export(conn: Any, out: Path, warmup_minutes: int) -> dict[str, Any]:
    out.mkdir(parents=True, exist_ok=True)
    params = {"warmup": warmup_minutes}
    counts: dict[str, int] = {}
    for name, sql in QUERIES.items():
        counts[name] = write_jsonl(out / f"{name}.jsonl", _stream(conn, sql, params, name))
        print(f"{name}: {counts[name]}")

    with conn.cursor() as cur:
        cur.execute(_EMBEDDINGS_COUNT, params)
        (total,) = cur.fetchone()
    matrix: np.ndarray | None = None
    index_rows: list[dict[str, Any]] = []
    for i, row in enumerate(_stream(conn, _EMBEDDINGS, params, "embeddings")):
        vector = np.asarray(row["vector"], dtype=np.float32)
        if matrix is None:
            matrix = np.lib.format.open_memmap(
                out / "embeddings.npy", mode="w+", dtype=np.float32, shape=(total, len(vector))
            )
        matrix[i] = vector
        index_rows.append({"trace_pk": row["trace_pk"], "model_name": row["model_name"], "row": i})
    if matrix is not None:
        matrix.flush()
    elif (out / "embeddings.npy").exists():
        (out / "embeddings.npy").unlink()
    counts["embeddings"] = write_jsonl(out / "embeddings.jsonl", index_rows)
    print(f"embeddings: {counts['embeddings']}")

    manifest = {
        "exported_at": datetime.now(UTC).isoformat(),
        "warmup_minutes": warmup_minutes,
        "counts": counts,
        "embedding_dim": None if matrix is None else int(matrix.shape[1]),
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=None, help="기본값: 설정의 dump_dir")
    args = parser.parse_args()
    config = yaml.safe_load(args.config.read_text(encoding="utf-8"))
    out = args.out or Path(config["dump_dir"])
    dsn = read_dsn()

    import psycopg

    with psycopg.connect(dsn) as conn:
        conn.read_only = True  # 읽기 전용 계정이어도 트랜잭션을 한 번 더 READ ONLY로 묶는다
        export(conn, out, int(config["warmup_minutes"]))
    print(f"덤프 위치: {out}")


if __name__ == "__main__":
    main()
