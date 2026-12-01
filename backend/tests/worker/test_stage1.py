"""1단계 결과 행 변환 — erd.md > 5.3 evaluations (점수 NUMERIC(5,4), 1단계 비용 0)."""

from decimal import Decimal

from src.interfaces.types import DetectionResult
from src.worker.results import TraceInput
from src.worker.stage1 import no_routing, stage1_row, to_eval_input


def _result(score: float, spans: bool) -> DetectionResult:
    span = [{"start": 0, "end": 5, "text": "Paris"}] if spans else []
    return {"trace_id": "t" * 32, "score": score, "spans": span, "latency_ms": 120}


def test_stage1_row_rounds_score_and_costs_nothing() -> None:
    row = stage1_row(7, "det-onnx-fp32", _result(0.123456, spans=True), "threshold")

    assert (row.trace_pk, row.stage, row.evaluator_key) == (7, 1, "det-onnx-fp32")
    assert row.score == Decimal("0.1235")
    assert (row.cost_usd, row.latency_ms, row.routed_reason) == (Decimal("0"), 120, "threshold")
    assert row.label == "HALLUCINATED"
    assert row.hallucination_spans == [{"start": 0, "end": 5, "text": "Paris"}]


def test_no_spans_is_supported() -> None:
    assert stage1_row(1, "d", _result(0.01, spans=False), "none").label == "SUPPORTED"


def test_default_routing_sends_nothing_to_stage2() -> None:
    assert no_routing([_result(0.99, spans=True)]) == [
        {"trace_id": "t" * 32, "to_stage2": False, "reason": "none"}
    ]


def test_eval_input_from_stored_contexts() -> None:
    trace = TraceInput(1, "t" * 32, "Q?", "A.", [{"doc_id": "d1", "text": "T", "score": 0.5}, "x"])

    assert to_eval_input(trace) == {
        "trace_id": "t" * 32,
        "question": "Q?",
        "answer": "A.",
        "contexts": [{"doc_id": "d1", "text": "T", "score": 0.5}],
    }
