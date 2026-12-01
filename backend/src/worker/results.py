"""검사 결과 INSERT repository — `evaluations`·`embeddings` (erd.md > 5.3, 둘 다 [IMMUTABLE]).

트랜잭션 경계는 `JobQueue.settle`이 정한다. 재처리(재시도·stale 회수) 때 이미 저장된 행이
있으면 건너뛴다.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.shared.models import Embedding


@dataclass(frozen=True)
class EmbeddingRow:
    trace_pk: int
    vector: list[float]
    model_name: str


async def insert_embeddings(
    session: AsyncSession, rows: Sequence[EmbeddingRow], now: datetime
) -> None:
    if not rows:
        return
    stmt = (
        insert(Embedding)
        .values(
            [
                {
                    "trace_pk": r.trace_pk,
                    "vector": r.vector,
                    "model_name": r.model_name,
                    "created_at": now,
                }
                for r in rows
            ]
        )
        .on_conflict_do_nothing(index_elements=["trace_pk"])
    )
    await session.execute(stmt)
