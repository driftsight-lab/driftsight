"""창 집계 — 트레이스 점수를 `WindowStats`로 묶는다(interfaces.md > 2.1, policies.md > 3.4).

표본 수는 1단계 검사가 끝난 트레이스 수다. 저장 계층이 이미 그 트레이스만 돌려준다.
"""

from collections.abc import Sequence

from src.drift.repository import TraceSample
from src.drift.window import Window
from src.interfaces.types import WindowStats


def window_stats(
    window: Window, samples: Sequence[TraceSample], *, with_embeddings: bool = False
) -> WindowStats:
    """창 1개의 집계. 표본이 없으면 환각 비율은 0.0이다(표본 0건은 항상 판정 보류).

    `with_embeddings`이면 임베딩이 있는 표본의 벡터만 `embeddings`에 담는다(없으면 빈 목록 —
    임베딩 거리 판정기가 30개 미만으로 보류한다). 아니면 `embeddings` 키를 두지 않는다.
    """
    count = len(samples)
    hallucinated = sum(1 for s in samples if s.hallucinated)
    stats = WindowStats(
        window_start=window.start.isoformat(),
        window_end=window.end.isoformat(),
        sample_count=count,
        scores=[s.quality for s in samples],
        hallucination_rate=hallucinated / count if count else 0.0,
    )
    if with_embeddings:
        stats["embeddings"] = [s.embedding for s in samples if s.embedding is not None]
    return stats


def split_by_window(
    windows: Sequence[Window], samples: Sequence[TraceSample], *, with_embeddings: bool = False
) -> list[WindowStats]:
    """여러 창 구간의 표본을 한 번에 읽은 뒤 창별로 나눈다(baseline 재조회용).

    창에 속하지 않는 표본은 버린다. 결과는 `windows`와 같은 순서다.
    """
    buckets: list[list[TraceSample]] = [[] for _ in windows]
    for sample in samples:
        for i, window in enumerate(windows):
            if window.contains(sample.started_at):
                buckets[i].append(sample)
                break
    return [
        window_stats(w, b, with_embeddings=with_embeddings)
        for w, b in zip(windows, buckets, strict=True)
    ]
