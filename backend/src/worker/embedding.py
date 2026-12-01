"""응답 임베딩 단계 — 실패를 격리한다(policies.md > 6.2 "임베딩 모델 실패").

임베딩이 실패해도 1·2단계 검사 결과는 저장되어야 한다. 이 단계는 예외를 올리지 않고
빈 결과를 돌려주며, 드리프트 판정은 그 구간에서 점수 기반 판정만 하게 된다.
"""

import logging
from collections.abc import Sequence

from src.interfaces.exceptions import PlatformError
from src.interfaces.protocols import Embedder
from src.worker.results import EmbeddingRow

logger = logging.getLogger(__name__)


def embed_answers(embedder: Embedder, answers: Sequence[tuple[int, str]]) -> list[EmbeddingRow]:
    """(trace_pk, 응답) 목록을 임베딩한다. 빈 응답은 건너뛰고, 실패하면 빈 리스트."""
    items = [(pk, text) for pk, text in answers if text]
    if not items:
        return []
    try:
        vectors = embedder.embed_batch([text for _, text in items])
    except PlatformError:
        logger.warning("embedding skipped for %d answers", len(items), exc_info=True)
        return []
    return [
        EmbeddingRow(trace_pk=pk, vector=vector, model_name=embedder.name)
        for (pk, _), vector in zip(items, vectors, strict=True)
    ]
