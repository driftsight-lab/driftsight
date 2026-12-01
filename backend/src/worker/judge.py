"""2단계 LLM 채점기 — interfaces.md > 5.2 Judge, `configs/prompts/judge-v1.md`.

- 프롬프트 파일의 `## system`·`## user` 절을 쓰고, 머리 주석(HTML)은 모델에 보내지 않는다
- 모델은 claim별 판정(JSON)만 낸다. `label`·`score`는 프롬프트 머리 주석의 규칙대로 코드가 계산한다
  - 근거 문서가 없으면 호출하지 않고 `UNVERIFIABLE`, score 0.5
  - unsupported·contradicted가 하나라도 있으면 `HALLUCINATED`, 아니면 `SUPPORTED`
  - score = supported 수 / 전체 claim 수 (claim 0개면 1.0). 높을수록 품질 좋음(stage 2 방향)
- 호출 실패는 `call_with_retry`(정책 6.1), 파싱 실패는 1회 다시 호출한 뒤 `JudgeParseError`
- 비용은 `CostCalculator`로만 계산한다. 파싱 재시도로 두 번 부른 토큰도 모두 합친다
"""

import json
import random
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from src.interfaces.exceptions import JudgeParseError
from src.interfaces.protocols import CostCalculator, LLMClient
from src.interfaces.types import EvalInput, JudgeResult, LLMMessage, RetrievedDoc, TokenUsage
from src.shared.models.enums import EvalLabel
from src.worker.llm import call_with_retry

JUDGE_BATCH_LIMIT = 50  # interfaces.md > 5.2 입력 1~50건
UNVERIFIABLE_SCORE = 0.5
VERDICTS = frozenset({"supported", "unsupported", "contradicted"})
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_SECTION = re.compile(r"^## (system|user)\s*$", re.MULTILINE)


@dataclass(frozen=True)
class JudgePrompt:
    """채점 프롬프트 1개 (kind=judge_prompt). `name`은 파일 이름(예: judge-v1)."""

    name: str
    system: str
    user: str

    @classmethod
    def parse(cls, name: str, text: str) -> "JudgePrompt":
        body = _COMMENT.sub("", text)
        parts = _SECTION.split(body)
        sections = dict(zip(parts[1::2], (p.strip() for p in parts[2::2]), strict=True))
        if not sections.get("system") or not sections.get("user"):
            raise ValueError(f"{name}: '## system' and '## user' sections are required")
        return cls(name, sections["system"], sections["user"])

    def render(self, item: EvalInput) -> list[LLMMessage]:
        user = (
            self.user.replace("{question}", item["question"])
            .replace("{contexts}", format_contexts(item["contexts"]))
            .replace("{answer}", item["answer"])
        )
        return [{"role": "system", "content": self.system}, {"role": "user", "content": user}]


def format_contexts(contexts: Sequence[RetrievedDoc]) -> str:
    return "\n\n".join(f"[{i}] {c['text']}" for i, c in enumerate(contexts, 1))


@dataclass(frozen=True)
class Verdict:
    score: float
    label: str
    reason: str


def parse_verdict(text: str) -> Verdict:
    """모델 응답에서 JSON 객체를 읽어 판정한다. 구조가 다르면 `ValueError`."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in judge output")
    data = json.loads(text[start : end + 1])
    claims, reason = data.get("claims"), data.get("reason")
    if not isinstance(claims, list) or not isinstance(reason, str):
        raise ValueError("judge output needs 'claims' list and 'reason' string")
    verdicts = [c.get("verdict") if isinstance(c, dict) else None for c in claims]
    if any(v not in VERDICTS for v in verdicts):
        raise ValueError(f"unknown verdict in {verdicts}")
    if not verdicts:
        return Verdict(1.0, EvalLabel.SUPPORTED.value, reason)
    supported = verdicts.count("supported")
    label = EvalLabel.SUPPORTED if supported == len(verdicts) else EvalLabel.HALLUCINATED
    return Verdict(supported / len(verdicts), label.value, reason)


class ClaudeJudge:
    """같은 모델·프롬프트로 한 건씩 채점한다. 생성 모델과 다른 등급이어야 한다(ADR-015)."""

    def __init__(
        self,
        client: LLMClient,
        cost: CostCalculator,
        *,
        model: str,
        prompt: JudgePrompt,
        max_tokens: int,
        timeout_sec: int,
        sleep: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self._client = client
        self._cost = cost
        self._model = model
        self._prompt = prompt
        self._max_tokens = max_tokens
        self._timeout = timeout_sec
        self._sleep = sleep
        self._rng = rng
        # 단가표에 채점 모델이 없으면 PricingNotFoundError로 기동을 멈춘다
        cost.calculate(model, {"input_tokens": 0, "output_tokens": 0})

    @property
    def name(self) -> str:
        """evaluations.evaluator_key — `{채점 모델}-{채점 프롬프트}` (judge-v1.md 머리 주석)."""
        return f"{self._model}-{self._prompt.name}"[:100]

    def judge_batch(
        self, inputs: Sequence[EvalInput], use_batch_api: bool = False
    ) -> list[JudgeResult]:
        if use_batch_api:
            raise NotImplementedError("the worker judges synchronously")
        if not 1 <= len(inputs) <= JUDGE_BATCH_LIMIT:
            raise ValueError(f"judge_batch takes 1~{JUDGE_BATCH_LIMIT} inputs, got {len(inputs)}")
        return [self._judge_one(item) for item in inputs]

    def _judge_one(self, item: EvalInput) -> JudgeResult:
        if not item["contexts"]:
            return {
                "trace_id": item["trace_id"],
                "score": UNVERIFIABLE_SCORE,
                "label": EvalLabel.UNVERIFIABLE.value,
                "reason": "No context documents to verify the answer against.",
                "usage": {"input_tokens": 0, "output_tokens": 0},
                "cost_usd": 0.0,
                "latency_ms": 0,
            }
        messages = self._prompt.render(item)
        usage: TokenUsage = {"input_tokens": 0, "output_tokens": 0}
        latency_ms = 0
        for attempt in range(2):  # 파싱 실패는 1회만 다시 부른다
            response = call_with_retry(
                lambda: self._client.complete(
                    messages, self._model, self._max_tokens, timeout_sec=self._timeout
                ),
                sleep=self._sleep,
                rng=self._rng,
            )
            usage = {
                "input_tokens": usage["input_tokens"] + response["usage"]["input_tokens"],
                "output_tokens": usage["output_tokens"] + response["usage"]["output_tokens"],
            }
            latency_ms += response["latency_ms"]
            try:
                verdict = parse_verdict(response["text"])
                break
            except ValueError as exc:
                if attempt == 1:
                    raise JudgeParseError(f"{self.name}: {exc}") from exc
        return {
            "trace_id": item["trace_id"],
            "score": verdict.score,
            "label": verdict.label,
            "reason": verdict.reason,
            "usage": usage,
            "cost_usd": self._cost.calculate(self._model, usage),
            "latency_ms": latency_ms,
        }
