"""MCP 도구 5종 정의 — api.md > 11.1 도구 목록 · 11.2 도구 스키마.

이름·설명·입력 스키마는 명세와 같다. 에이전트 루프(LLM 도구 목록)와 MCP 서버가 함께 쓴다.
"""

from typing import Any

from src.shared.models.enums import DetectorName, McpTool, QualityMetric, VersionKind

_TIME = {"type": "string", "description": "ISO 8601 UTC"}

TOOL_SPECS: tuple[dict[str, Any], ...] = (
    {
        "name": McpTool.LIST_VERSION_CHANGES.value,
        "description": "지정 기간에 발생한 버전 변경 이력을 최신순으로 반환한다.",
        "input_schema": {
            "type": "object",
            "properties": {
                "from": {"type": "string", "description": "시작 시각 (ISO 8601 UTC)"},
                "to": {"type": "string", "description": "종료 시각 (ISO 8601 UTC)"},
                "kind": {"type": "string", "enum": [k.value for k in VersionKind]},
            },
            "required": ["from", "to"],
        },
    },
    {
        "name": McpTool.GET_QUALITY_TIMESERIES.value,
        "description": "지표의 5분 창 품질 시계열을 판정 결과와 함께 반환한다.",
        "input_schema": {
            "type": "object",
            "properties": {
                "metric": {"type": "string", "enum": [m.value for m in QualityMetric]},
                "from": _TIME,
                "to": _TIME,
                "detectorName": {
                    "type": "string",
                    "enum": [d.value for d in DetectorName],
                    "description": "생략하면 조사 중인 인시던트의 판정기",
                },
            },
            "required": ["metric", "from", "to"],
        },
    },
    {
        "name": McpTool.COMPARE_VERSIONS.value,
        "description": "두 버전의 평균 품질·환각 비율·비용·지연을 표본 수와 함께 비교한다.",
        "input_schema": {
            "type": "object",
            "properties": {
                "kind": {"type": "string"},
                "versionIdA": {"type": "integer"},
                "versionIdB": {"type": "integer"},
                "from": _TIME,
                "to": _TIME,
            },
            "required": ["kind", "versionIdA", "versionIdB"],
        },
    },
    {
        "name": McpTool.SEARCH_TRACES.value,
        "description": (
            "버전·점수 범위·라벨 조건으로 트레이스를 찾아 요약을 반환한다. 본문은 300자로 잘린다."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "from": _TIME,
                "to": _TIME,
                "versionId": {"type": "integer"},
                "minScore": {
                    "type": "number",
                    "minimum": 0,
                    "maximum": 1,
                    "description": "1단계 환각 의심 점수 하한 (높을수록 의심)",
                },
                "label": {
                    "type": "string",
                    "enum": ["SUPPORTED", "HALLUCINATED", "UNVERIFIABLE"],
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 20},
            },
            "required": ["from", "to"],
        },
    },
    {
        "name": McpTool.GET_JUDGE_FEEDBACK.value,
        "description": (
            "트레이스 1건의 1·2단계 검사 결과(점수·라벨·채점 이유·환각 구간)를 반환한다."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "traceId": {"type": "string", "description": "32자 hex 트레이스 ID"},
            },
            "required": ["traceId"],
        },
    },
)
