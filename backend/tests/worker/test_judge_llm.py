"""2단계 채점 실제 호출 — Anthropic API 필요, 비용 발생 (`pytest -m llm`).

기본 실행(`pytest -q`)에서는 제외된다. 채점 모델·프롬프트가 바뀌었을 때 응답 형식이
파싱 규칙과 맞는지 로컬에서 1건으로 확인한다.
"""

import os
from pathlib import Path

import pytest

from src.worker.main import build_judge, load_judge_configs
from src.worker.settings import WorkerSettings

pytestmark = pytest.mark.llm
REPO = Path(__file__).resolve().parents[3]


def test_real_judge_returns_parsable_verdict(monkeypatch: pytest.MonkeyPatch) -> None:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        pytest.skip("ANTHROPIC_API_KEY is not set")
    monkeypatch.setenv("DATABASE_URL", os.environ.get("DATABASE_URL", "postgresql://unused"))
    monkeypatch.setenv("CONFIGS_DIR", str(REPO / "configs"))
    settings = WorkerSettings()  # type: ignore[call-arg]
    judge = build_judge(settings, load_judge_configs(settings))

    [result] = judge.judge_batch(
        [
            {
                "trace_id": "0" * 32,
                "question": "What is the capital of France?",
                "answer": "Paris is the capital of France. It was founded in 1820.",
                "contexts": [
                    {"doc_id": "d1", "text": "Paris is the capital of France.", "score": 1.0}
                ],
            }
        ]
    )

    assert result["label"] in {"SUPPORTED", "HALLUCINATED"}
    assert 0.0 <= result["score"] <= 1.0
    assert result["usage"]["input_tokens"] > 0 and result["cost_usd"] > 0
