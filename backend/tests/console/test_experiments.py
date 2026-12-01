"""채점자 신뢰도 결과 파일 선택 규칙 — api.md > 8.2 저장 위치."""

import json
from pathlib import Path
from typing import Any

from src.console.experiments.results import FIELDS, find_judge_reliability


def _metrics(judge_key: str = "claude-sonnet-5-5-judge-pairwise-v1", **over: Any) -> dict:
    base: dict[str, Any] = {
        "judgeKey": judge_key,
        "sampleCount": 181,
        "agreementRate": 0.78,
        "agreementRateWithTies": 0.61,
        "cohensKappa": 0.39,
        "humanAgreementRate": 0.67,
        "positionBias": {"swapConsistency": 0.76},
        "lengthBias": {"longerWinRate": 0.68},
        "confusionMatrix": {"labels": ["A", "B", "tie"], "rows": "human", "cols": "judge"},
        "disagreements": [],
        "details": {"costUsd": 1.2},
    }
    base.update(over)
    return base


def _write(root: Path, run_id: str, body: dict | str) -> None:
    run_dir = root / "B" / run_id
    run_dir.mkdir(parents=True)
    text = body if isinstance(body, str) else json.dumps(body)
    (run_dir / "metrics.json").write_text(text, encoding="utf-8")


def test_missing_directory_returns_empty(tmp_path: Path) -> None:
    got = find_judge_reliability(tmp_path / "none")
    assert got["sampleCount"] == 0
    assert got["runId"] is None
    assert got["disagreements"] == []


def test_latest_run_wins_and_extra_fields_dropped(tmp_path: Path) -> None:
    _write(tmp_path, "20261115-judge-reliability-b1-s42", _metrics(sampleCount=100))
    _write(tmp_path, "20261201-judge-reliability-b1-s42", _metrics(sampleCount=181))
    got = find_judge_reliability(tmp_path)
    assert got["runId"] == "20261201-judge-reliability-b1-s42"
    assert got["sampleCount"] == 181
    assert set(got) == {"runId", *FIELDS}


def test_judge_key_filter_and_run_id(tmp_path: Path) -> None:
    _write(tmp_path, "20261115-judge-reliability-b1-s42", _metrics("old-judge"))
    _write(tmp_path, "20261201-judge-reliability-b1-s42", _metrics("new-judge"))
    assert find_judge_reliability(tmp_path, judge_key="old-judge")["runId"].startswith("20261115")
    got = find_judge_reliability(tmp_path, run_id="20261115-judge-reliability-b1-s42")
    assert got["judgeKey"] == "old-judge"
    assert find_judge_reliability(tmp_path, judge_key="nobody")["sampleCount"] == 0


def test_broken_or_foreign_runs_skipped(tmp_path: Path) -> None:
    _write(tmp_path, "20261115-judge-reliability-b1-s42", _metrics())
    _write(tmp_path, "20261201-judge-reliability-b1-s42", "{not json")
    _write(tmp_path, "20261130-judge-reliability-b1-s7", {"judgeKey": "x"})
    _write(tmp_path, "20261202-routing-grid-self-rag-s42", _metrics())
    got = find_judge_reliability(tmp_path)
    assert got["runId"] == "20261115-judge-reliability-b1-s42"


def test_run_id_outside_pattern_is_not_read(tmp_path: Path) -> None:
    _write(tmp_path, "20261115-judge-reliability-b1-s42", _metrics())
    for bad in ("../B/20261115-judge-reliability-b1-s42", "..", "20261115-judge-reliability-b1"):
        assert find_judge_reliability(tmp_path, run_id=bad)["sampleCount"] == 0
