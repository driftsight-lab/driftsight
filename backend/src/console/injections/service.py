"""주입 실험 서비스 — 시나리오 목록·회차 시작·조회 (api.md > 9, policies.md > 3.7).

회차 시작은 요청 트랜잭션과 따로 커밋한다. RAG가 회차 행을 자기 연결로 읽기 때문에, RAG를
호출하기 전에 행이 커밋돼 있어야 한다. RAG 호출이 실패하면 회차를 `ABORTED`로 닫는다.
"""

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.console.errors import ApiError
from src.console.injections import repository as repo
from src.console.injections.idempotency import IdempotencyCache
from src.console.injections.rag_client import RunStarter
from src.console.params import iso
from src.rag.injection.scenario import (
    ConfigCatalog,
    Scenario,
    ScenarioError,
    load_scenario,
    parse_scenario,
    scenario_files,
)
from src.rag.injection.traffic import planned_times
from src.shared.models import InjectionEvent, InjectionRun
from src.shared.models.enums import InjectionMode

logger = logging.getLogger(__name__)

# RAG 배포 검색 설정 파일 (src/rag/main.py RETRIEVAL_SOURCE와 같은 파일) — 적재 청크 크기의 기준
DEPLOY_RETRIEVAL_FILE = Path("retrieval") / "rag-retrieval-v1.yaml"


@dataclass
class InjectionDeps:
    configs_dir: Path
    starter: RunStarter | None  # None이면 RAG 내부 실행 비활성(RAG_INTERNAL_TOKEN 미설정)
    idempotency: IdempotencyCache = field(default_factory=IdempotencyCache)

    @property
    def scenarios_dir(self) -> Path:
        return self.configs_dir / "scenarios"

    def catalog(self) -> ConfigCatalog:
        raw = yaml.safe_load((self.configs_dir / DEPLOY_RETRIEVAL_FILE).read_text("utf-8"))
        return ConfigCatalog.from_dir(self.configs_dir, chunk_size=int(raw["chunk_size"]))


def _traffic_out(t: dict[str, Any]) -> dict[str, Any]:
    return {
        "questionSet": t.get("question_set"),
        "rps": t.get("rps"),
        "durationMin": t.get("duration_min"),
    }


def _baseline_out(b: dict[str, Any]) -> dict[str, Any]:
    return {
        "prompt": b.get("prompt"),
        "model": b.get("model"),
        "topK": b.get("top_k"),
        "chunkSize": b.get("chunk_size"),
    }


def _scenario_item(sid: str, path: Path, catalog: ConfigCatalog) -> dict[str, Any]:
    try:
        scn = parse_scenario(path, catalog)
    except ScenarioError as exc:
        try:
            raw = yaml.safe_load(path.read_text("utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            raw = None
        data: dict[str, Any] = raw if isinstance(raw, dict) else {}
        traffic_raw = data.get("traffic")
        events_raw = data.get("events")
        traffic: dict[str, Any] = traffic_raw if isinstance(traffic_raw, dict) else {}
        events: list[Any] = events_raw if isinstance(events_raw, list) else []
        return {
            "scenarioId": sid,
            "title": str(data.get("title") or ""),
            "label": data.get("label"),
            "seed": data.get("seed"),
            "traffic": _traffic_out(traffic),
            "eventCount": len(events),
            "valid": False,
            "errors": exc.reasons,
            "warnings": [],
        }
    return {
        "scenarioId": scn.scenario_id,
        "title": scn.title,
        "label": scn.label,
        "seed": scn.seed,
        "traffic": _traffic_out(scn.traffic.as_dict()),
        "eventCount": len(scn.events),
        "valid": True,
        "errors": [],
        "warnings": list(scn.warnings),
    }


def list_scenarios(deps: InjectionDeps) -> list[dict[str, Any]]:
    catalog = deps.catalog()
    return [
        _scenario_item(sid, p, catalog) for sid, p in scenario_files(deps.scenarios_dir).items()
    ]


def _load(deps: InjectionDeps, scenario_id: str) -> Scenario:
    try:
        return load_scenario(scenario_id, deps.scenarios_dir, deps.catalog())
    except LookupError as exc:
        raise ApiError("SCENARIO_NOT_FOUND") from exc
    except ScenarioError as exc:
        details = [{"field": "scenario", "reason": r} for r in exc.reasons]
        raise ApiError("INVALID_REQUEST", details=details) from exc


async def start_run(
    sessions: async_sessionmaker[AsyncSession],
    deps: InjectionDeps,
    *,
    scenario_id: str,
    mode: InjectionMode,
    seed: int | None,
    immediate: bool,
    now: datetime,
) -> dict[str, Any]:
    if immediate and mode == InjectionMode.EXPERIMENT:
        # 즉시 주입은 주입 시각을 무시해 탐지 지연 측정을 왜곡한다 (api.md > 9.2)
        raise ApiError(
            "INVALID_REQUEST",
            details=[{"field": "immediate", "reason": "experiment 모드에서는 쓸 수 없습니다."}],
        )
    scn = _load(deps, scenario_id)
    if deps.starter is None:
        raise ApiError("INJECTION_UNAVAILABLE")

    run_id = uuid.uuid4()
    times = planned_times(now, [e.at_minute for e in scn.events], immediate=immediate)
    events = [
        repo.NewEvent(planned_at=t, change=dict(e.change), is_decoy=e.is_decoy)
        for t, e in zip(times, scn.events, strict=True)
    ]
    async with sessions() as session, session.begin():
        if await repo.lock_and_check_running(session):
            raise ApiError("INJECTION_ALREADY_RUNNING")
        await repo.insert_run(
            session,
            run_id=run_id,
            scenario_id=scn.scenario_id,
            scenario_hash=scn.content_hash,
            seed=scn.seed if seed is None else seed,
            mode=mode.value,
            baseline=scn.baseline,
            traffic=scn.traffic.as_dict(),
            started_at=now,
            events=events,
        )

    status = await deps.starter.start(run_id)
    if status != 202:
        async with sessions() as session, session.begin():
            await repo.abort_run(session, run_id, now)
        logger.warning("injection run %s not started by rag: HTTP %s", run_id, status)
        raise ApiError("INJECTION_ALREADY_RUNNING" if status == 409 else "INJECTION_UNAVAILABLE")

    return {
        "runId": str(run_id),
        "scenarioId": scn.scenario_id,
        "mode": mode.value,
        "status": "RUNNING",
        "startedAt": iso(now),
        "plannedEvents": [
            {"plannedAt": iso(e.planned_at), "change": e.change, "isDecoy": e.is_decoy}
            for e in events
        ],
    }


def _run_summary(run: InjectionRun) -> dict[str, Any]:
    return {
        "runId": str(run.id),
        "scenarioId": run.scenario_id,
        "mode": run.mode,
        "status": run.status,
        "seed": run.seed,
        "startedAt": iso(run.started_at),
        "endedAt": iso(run.ended_at),
    }


async def list_runs(
    session: AsyncSession, f: repo.RunFilter, *, page: int, size: int
) -> tuple[list[dict[str, Any]], int]:
    runs, total = await repo.list_runs(session, f, page=page, size=size)
    return [_run_summary(r) for r in runs], total


def _event_out(e: InjectionEvent) -> dict[str, Any]:
    return {
        "plannedAt": iso(e.planned_at),
        "appliedAt": iso(e.applied_at),
        "change": e.change,
        "isDecoy": e.is_decoy,
        "changeId": e.version_change_id,
    }


async def get_run(session: AsyncSession, run_id: uuid.UUID) -> dict[str, Any]:
    found = await repo.get_run(session, run_id)
    if found is None:
        raise ApiError("INJECTION_RUN_NOT_FOUND")
    run, events = found
    return {
        "runId": str(run.id),
        "scenarioId": run.scenario_id,
        "scenarioHash": run.scenario_hash,
        "seed": run.seed,
        "mode": run.mode,
        "status": run.status,
        "baseline": _baseline_out(run.baseline),
        "traffic": _traffic_out(run.traffic),
        "startedAt": iso(run.started_at),
        "endedAt": iso(run.ended_at),
        "events": [_event_out(e) for e in events],
    }
