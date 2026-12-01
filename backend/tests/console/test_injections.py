"""주입 실험 API 단위 — 중복 요청 키, 즉시 주입 거부, 시나리오 목록 (DB 없이)."""

import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from src.console.errors import ApiError
from src.console.injections.idempotency import IdempotencyCache
from src.console.injections.router import _idempotency_key
from src.console.injections.service import InjectionDeps, list_scenarios, start_run
from src.shared.models.enums import InjectionMode

REPO = Path(__file__).resolve().parents[3]
CONFIGS = REPO / "configs"


def test_idempotency_cache_expires_and_is_per_user() -> None:
    now = [0.0]
    cache = IdempotencyCache(ttl=60, clock=lambda: now[0])
    cache.put("u1", "k", 202, {"runId": "r"})

    assert cache.get("u1", "k") == (202, {"runId": "r"})
    assert cache.get("u2", "k") is None
    now[0] = 60.0
    assert cache.get("u1", "k") is None


def test_idempotency_key_must_be_uuid4() -> None:
    key = "3f1c2b4a-8d6e-4f00-9a1b-2c3d4e5f6a7b"
    assert _idempotency_key(key.upper()) == key
    for bad in (None, "abc", "3f1c2b4a-8d6e-1f00-9a1b-2c3d4e5f6a7b"):  # 마지막은 v1
        with pytest.raises(ApiError) as exc:
            _idempotency_key(bad)
        assert exc.value.code == "INVALID_REQUEST"


@pytest.mark.asyncio
async def test_immediate_rejected_in_experiment_mode() -> None:
    deps = InjectionDeps(configs_dir=CONFIGS, starter=None)

    with pytest.raises(ApiError) as exc:
        await start_run(
            None,  # type: ignore[arg-type]  # DB에 닿기 전에 거부된다
            deps,
            scenario_id="SCN-001",
            mode=InjectionMode.EXPERIMENT,
            seed=None,
            immediate=True,
            now=datetime(2026, 12, 1, tzinfo=UTC),
        )
    assert exc.value.code == "INVALID_REQUEST"
    assert exc.value.details[0]["field"] == "immediate"


@pytest.mark.asyncio
async def test_unknown_scenario_and_disabled_runner() -> None:
    deps = InjectionDeps(configs_dir=CONFIGS, starter=None)
    kwargs = {"mode": InjectionMode.DEMO, "seed": None, "immediate": True}
    now = datetime(2026, 12, 1, tzinfo=UTC)

    with pytest.raises(ApiError) as missing:
        await start_run(None, deps, scenario_id="SCN-999", now=now, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(ApiError) as disabled:
        await start_run(None, deps, scenario_id="SCN-001", now=now, **kwargs)  # type: ignore[arg-type]
    assert missing.value.code == "SCENARIO_NOT_FOUND"
    assert disabled.value.code == "INJECTION_UNAVAILABLE"


def test_scenario_list_reports_valid_and_invalid(tmp_path: Path) -> None:
    configs = tmp_path / "configs"
    shutil.copytree(CONFIGS, configs)
    (configs / "scenarios" / "SCN-009-broken.yaml").write_text(
        "scenario_id: SCN-009\ntitle: broken\nlabel: 1\nevents: []\n", encoding="utf-8"
    )

    items = {i["scenarioId"]: i for i in list_scenarios(InjectionDeps(configs, None))}

    assert items["SCN-001"]["valid"] is True and items["SCN-001"]["eventCount"] == 2
    assert items["SCN-001"]["traffic"] == {
        "questionSet": "msmarco_eval_v1",
        "rps": 0.5,
        "durationMin": 90,
    }
    assert "isDecoy" not in str(items["SCN-001"])  # 목록에는 정답을 싣지 않는다
    assert items["SCN-009"]["valid"] is False and items["SCN-009"]["errors"]
