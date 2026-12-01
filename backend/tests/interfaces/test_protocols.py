"""인터페이스 선언 — interfaces.md > 3. 인터페이스 목록·5장 메서드 목록과 멤버가 같은지."""

import inspect

import pytest

from src.interfaces import protocols as p

MEMBERS = {
    p.Detector: {"name", "detect_batch"},
    p.Judge: {"name", "judge_batch"},
    p.Router: {"route"},
    p.DriftDetector: {"name", "required_metric", "judge"},
    p.Embedder: {"name", "dimension", "embed_batch"},
    p.LLMClient: {"complete", "complete_with_tools"},
    p.CostCalculator: {"pricing_version", "calculate"},
    p.Notifier: {"channel", "send"},
}


@pytest.mark.parametrize(("protocol", "members"), MEMBERS.items())
def test_protocol_members_match_spec(protocol: type, members: set[str]) -> None:
    declared = {name for name in vars(protocol) if not name.startswith("_")}
    assert declared == members


@pytest.mark.parametrize(
    ("method", "params"),
    [
        (p.Detector.detect_batch, ["self", "inputs"]),
        (p.Judge.judge_batch, ["self", "inputs", "use_batch_api"]),
        (p.Router.route, ["self", "results", "threshold", "sample_rate", "rng_seed"]),
        (p.DriftDetector.judge, ["self", "current", "baseline", "config"]),
        (p.Embedder.embed_batch, ["self", "texts"]),
        (
            p.CostCalculator.calculate,
            ["self", "model", "usage", "batch_api", "cached_input_tokens"],
        ),
        (p.Notifier.send, ["self", "payload"]),
    ],
)
def test_batch_first_signatures(method: object, params: list[str]) -> None:
    assert list(inspect.signature(method).parameters) == params  # type: ignore[arg-type]


def test_batch_limits_match_input_constraints() -> None:
    # 7.1 입력 제약
    assert (p.DETECTOR_MAX_BATCH, p.JUDGE_MAX_BATCH, p.EMBEDDER_MAX_BATCH) == (16, 50, 64)
