"""ORM 메타데이터 — 테이블·제약·인덱스가 erd.md > 10. DDL과 일치하는지 (DB 불필요)."""

from sqlalchemy import CheckConstraint, UniqueConstraint

from src.shared.db import Base
from src.shared.models import (  # noqa: F401 — metadata 등록
    Embedding,
    EvalJob,
    Evaluation,
    Span,
    Trace,
    Version,
    VersionChange,
)
from src.shared.models.enums import VersionKind, check_in

CORE_TABLES = {
    "traces",
    "spans",
    "versions",
    "version_changes",
    "eval_jobs",
    "evaluations",
    "embeddings",
}


def _constraint_names(table_name: str, kind: type) -> set[str]:
    table = Base.metadata.tables[table_name]
    return {c.name for c in table.constraints if isinstance(c, kind) and c.name}


def test_core_tables_registered() -> None:
    assert set(Base.metadata.tables) >= CORE_TABLES


def test_unique_constraints_match_erd() -> None:
    assert "uq_traces_trace_id" in _constraint_names("traces", UniqueConstraint)
    assert "uq_spans_span_id" in _constraint_names("spans", UniqueConstraint)
    assert "uq_versions_kind_hash" in _constraint_names("versions", UniqueConstraint)
    assert "uq_eval_jobs_trace" in _constraint_names("eval_jobs", UniqueConstraint)
    assert "uq_evaluations_trace_stage_evaluator" in _constraint_names(
        "evaluations", UniqueConstraint
    )


def test_code_value_checks_present() -> None:
    assert "ck_versions_kind" in _constraint_names("versions", CheckConstraint)
    assert "ck_traces_status" in _constraint_names("traces", CheckConstraint)
    assert "ck_eval_jobs_status" in _constraint_names("eval_jobs", CheckConstraint)
    assert "ck_evaluations_routed" in _constraint_names("evaluations", CheckConstraint)


def test_check_in_renders_all_values() -> None:
    expr = check_in("kind", VersionKind)

    assert expr == (
        "kind IN ('prompt','model','retrieval','judge_prompt','routing','pricing','notification')"
    )


def test_immutable_tables_have_no_updated_at() -> None:
    # erd.md > 1. 설계 원칙 — [IMMUTABLE] 테이블은 updated_at을 두지 않는다
    for name in ("traces", "spans", "versions", "version_changes", "evaluations", "embeddings"):
        assert "updated_at" not in Base.metadata.tables[name].c
    assert "updated_at" in Base.metadata.tables["eval_jobs"].c


def test_partial_queue_index() -> None:
    index = next(
        i for i in Base.metadata.tables["eval_jobs"].indexes if i.name == "idx_eval_jobs_queue"
    )

    assert str(index.dialect_options["postgresql"]["where"]) == "status = 'PENDING'"


def test_corpus_chunks_table_and_hnsw_index() -> None:
    # erd.md > 5.7 — 검색 설정 버전별 청크, 재적재 중복 방지, HNSW 코사인 인덱스
    table = Base.metadata.tables["corpus_chunks"]
    index = next(i for i in table.indexes if i.name == "idx_corpus_chunks_embedding")

    assert "uq_corpus_chunks_doc_chunk" in _constraint_names("corpus_chunks", UniqueConstraint)
    assert "updated_at" not in table.c
    assert index.dialect_options["postgresql"]["using"] == "hnsw"
    assert index.dialect_options["postgresql"]["ops"] == {"embedding": "vector_cosine_ops"}


OPS_TABLES = {
    "quality_windows",
    "incidents",
    "agent_steps",
    "notifications",
    "injection_runs",
    "injection_events",
    "users",
    "sessions",
}


def test_ops_tables_registered() -> None:
    # erd.md > 5.4~5.6 — 감시·실험·계정 도메인 8개 테이블
    assert set(Base.metadata.tables) >= OPS_TABLES


def test_ops_unique_constraints_match_erd() -> None:
    assert "uq_quality_windows" in _constraint_names("quality_windows", UniqueConstraint)
    assert "uq_agent_steps_order" in _constraint_names("agent_steps", UniqueConstraint)
    assert "uq_notifications_incident_channel" in _constraint_names(
        "notifications", UniqueConstraint
    )
    assert "uq_injection_events_version_change" in _constraint_names(
        "injection_events", UniqueConstraint
    )
    assert "uq_users_username" in _constraint_names("users", UniqueConstraint)
    assert "uq_sessions_token_hash" in _constraint_names("sessions", UniqueConstraint)


def test_open_incident_partial_unique_index() -> None:
    # erd.md > 7 감시·분석 1 — 같은 지표·판정기로 열린 인시던트는 하나뿐
    index = next(
        i for i in Base.metadata.tables["incidents"].indexes if i.name == "uq_incidents_open_metric"
    )

    assert index.unique
    assert [c.name for c in index.columns] == ["metric", "detector_name"]
    assert str(index.dialect_options["postgresql"]["where"]) == (
        "status IN ('OPEN','INVESTIGATING')"
    )


def test_ops_code_value_checks_present() -> None:
    assert "ck_quality_windows_detector" in _constraint_names("quality_windows", CheckConstraint)
    assert "ck_incidents_status" in _constraint_names("incidents", CheckConstraint)
    assert "ck_agent_steps_tool" in _constraint_names("agent_steps", CheckConstraint)
    assert "ck_notifications_status" in _constraint_names("notifications", CheckConstraint)
    assert "ck_injection_runs_mode" in _constraint_names("injection_runs", CheckConstraint)


def test_ops_immutable_tables_have_no_updated_at() -> None:
    for name in ("quality_windows", "agent_steps", "injection_events", "sessions"):
        assert "updated_at" not in Base.metadata.tables[name].c
    for name in ("incidents", "notifications", "injection_runs", "users"):
        assert "updated_at" in Base.metadata.tables[name].c


def test_trace_injection_run_foreign_key() -> None:
    column = Base.metadata.tables["traces"].c["injection_run_id"]
    (fk,) = column.foreign_keys

    assert fk.target_fullname == "injection_runs.id"
    assert fk.ondelete == "RESTRICT"
