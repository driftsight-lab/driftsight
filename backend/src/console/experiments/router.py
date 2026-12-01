"""실험 지표 API — api.md > 8.2 채점자 신뢰도 조회."""

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

from src.console.deps import CurrentOperator
from src.console.experiments.results import find_judge_reliability
from src.console.responses import ok

router = APIRouter(prefix="/api/v1/experiments")


@router.get("/judge-reliability")
async def judge_reliability(
    _: CurrentOperator,
    request: Request,
    judge_key: Annotated[str | None, Query(alias="judgeKey", max_length=200)] = None,
    run_id: Annotated[str | None, Query(alias="runId", max_length=200)] = None,
) -> JSONResponse:
    results_dir: Path = request.app.state.experiment_results_dir
    return ok(find_judge_reliability(results_dir, judge_key=judge_key, run_id=run_id))
