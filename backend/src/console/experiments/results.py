"""실험 결과 파일 읽기 — api.md > 8.2 저장 위치 (결과 JSON 파일).

- 채점자 신뢰도 회차는 `B/{YYYYMMDD}-judge-reliability-{실험명}-s{seed}/metrics.json`
- 디렉터리 이름이 `runId`다. 요청의 `runId`는 이름 형식을 검사한 뒤 목록에서 찾기만 하고,
  경로로 이어 붙이지 않는다
- 응답 필드가 빠진 파일은 건너뛰고 로그만 남긴다. 파일의 그 밖의 필드는 싣지 않는다
"""

import json
import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

JUDGE_RELIABILITY_TASK = "B"
RUN_ID = re.compile(r"^\d{8}-judge-reliability-[a-z0-9-]+-s\d+$")

# api.md 8.2 응답 필드 (runId 제외) — 이 키가 모두 있어야 회차로 인정한다
FIELDS = (
    "judgeKey",
    "sampleCount",
    "agreementRate",
    "agreementRateWithTies",
    "cohensKappa",
    "humanAgreementRate",
    "positionBias",
    "lengthBias",
    "confusionMatrix",
    "disagreements",
)


def empty_reliability(judge_key: str | None) -> dict[str, Any]:
    """결과 없음 — 404가 아니라 표본 0건 (api.md 8.2)."""
    return {
        "runId": None,
        "judgeKey": judge_key,
        "sampleCount": 0,
        "agreementRate": None,
        "agreementRateWithTies": None,
        "cohensKappa": None,
        "humanAgreementRate": None,
        "positionBias": {"swapConsistency": None},
        "lengthBias": {"longerWinRate": None},
        "confusionMatrix": None,
        "disagreements": [],
    }


def _load(run_dir: Path) -> dict[str, Any] | None:
    path = run_dir / "metrics.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("skip experiment result %s: %s", run_dir.name, type(exc).__name__)
        return None
    if not isinstance(raw, dict) or any(field not in raw for field in FIELDS):
        logger.warning("skip experiment result %s: missing fields", run_dir.name)
        return None
    return {"runId": run_dir.name, **{field: raw[field] for field in FIELDS}}


def _run_dirs(results_dir: Path) -> list[Path]:
    task_dir = results_dir / JUDGE_RELIABILITY_TASK
    if not task_dir.is_dir():
        return []
    runs = [p for p in task_dir.iterdir() if p.is_dir() and RUN_ID.match(p.name)]
    return sorted(runs, key=lambda p: p.name, reverse=True)


def find_judge_reliability(
    results_dir: Path, *, judge_key: str | None = None, run_id: str | None = None
) -> dict[str, Any]:
    """조건에 맞는 최신 회차(또는 지정 회차)의 지표. 없으면 표본 0건 응답."""
    if run_id is not None and not RUN_ID.match(run_id):
        return empty_reliability(judge_key)
    for run_dir in _run_dirs(results_dir):
        if run_id is not None and run_dir.name != run_id:
            continue
        found = _load(run_dir)
        if found is None:
            continue
        if judge_key is not None and found["judgeKey"] != judge_key:
            continue
        return found
    return empty_reliability(judge_key)
