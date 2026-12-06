"""과제 C DB 덤프 — DSN 처리·값 변환·덤프 파일 구성 (DB 없이)."""

import json
import re
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Self
from uuid import UUID

import numpy as np
import pytest

from src.evaluate import drift_export as ex


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("postgresql+asyncpg://u:p@h:5433/db", "postgresql://u:p@h:5433/db"),
        ("postgresql+psycopg://u:p@h/db", "postgresql://u:p@h/db"),
        ("postgres://u:p@h/db", "postgres://u:p@h/db"),
        ("  postgresql://u:p@h/db\n", "postgresql://u:p@h/db"),
    ],
)
def test_normalize_dsn(raw: str, expected: str) -> None:
    assert ex.normalize_dsn(raw) == expected


def test_missing_dsn_exits_without_secret() -> None:
    with pytest.raises(SystemExit) as info:
        ex.read_dsn({})
    assert ex.DSN_ENV in str(info.value)
    assert ex.read_dsn({ex.DSN_ENV: "postgresql+asyncpg://u:p@h/db"}) == "postgresql://u:p@h/db"


def test_jsonable_converts_db_values() -> None:
    kst = timezone(timedelta(hours=9))
    row = {
        "at": datetime(2026, 12, 1, 9, 0, tzinfo=kst),
        "id": UUID("12345678-1234-5678-1234-567812345678"),
        "score": Decimal("0.1234"),
        "change": {"prompt": "rag-qa-v1-terse", "n": [Decimal("1.5")]},
    }
    assert ex.jsonable(row) == {
        "at": "2026-12-01T00:00:00+00:00",
        "id": "12345678-1234-5678-1234-567812345678",
        "score": 0.1234,
        "change": {"prompt": "rag-qa-v1-terse", "n": [1.5]},
    }
    with pytest.raises(ValueError):
        ex.jsonable(datetime(2026, 12, 1))  # naive 시각은 거부


def test_write_jsonl(tmp_path: Path) -> None:
    n = ex.write_jsonl(tmp_path / "x.jsonl", [{"a": 1}, {"a": Decimal("2.5")}])
    lines = (tmp_path / "x.jsonl").read_text(encoding="utf-8").splitlines()
    assert n == 2 and [json.loads(x) for x in lines] == [{"a": 1}, {"a": 2.5}]


def test_queries_are_read_only() -> None:
    words = "INSERT|UPDATE|DELETE|CREATE|DROP|ALTER|TRUNCATE|GRANT"
    write = re.compile(rf"\b({words})\b", re.IGNORECASE)
    for sql in [*ex.QUERIES.values(), ex._EMBEDDINGS, ex._EMBEDDINGS_COUNT]:
        assert write.search(sql) is None, sql


class FakeCursor:
    def __init__(self, conn: "FakeConn", name: str | None) -> None:
        self.conn, self.name, self.itersize = conn, name, 0
        self.rows: list[Any] = []

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def execute(self, sql: str, params: dict[str, Any]) -> None:
        assert params == {"warmup": 60}
        key = (self.name or "count").removeprefix("dump_")
        self.rows = self.conn.data[key]

    def fetchone(self) -> Any:
        return self.rows[0]

    def __iter__(self) -> Any:
        return iter(self.rows)


class FakeConn:
    def __init__(self, data: dict[str, list[Any]]) -> None:
        self.data = data

    def cursor(self, name: str | None = None, row_factory: Any = None) -> FakeCursor:
        return FakeCursor(self, name)


def test_export_writes_dump_files(tmp_path: Path) -> None:
    pytest.importorskip("psycopg")
    at = datetime(2026, 12, 1, tzinfo=UTC)
    data: dict[str, list[Any]] = {name: [] for name in ex.QUERIES}
    data["traces"] = [{"id": 1, "started_at": at, "status": "OK", "injection_run_id": None}]
    data["count"] = [(2,)]
    data["embeddings"] = [
        {"trace_pk": 1, "model_name": "m@r", "vector": [1.0, 0.0, 0.0]},
        {"trace_pk": 2, "model_name": "m@r", "vector": [0.0, 1.0, 0.0]},
    ]
    manifest = ex.export(FakeConn(data), tmp_path, 60)

    assert manifest["counts"]["traces"] == 1 and manifest["counts"]["embeddings"] == 2
    assert manifest["embedding_dim"] == 3
    matrix = np.load(tmp_path / "embeddings.npy")
    assert matrix.shape == (2, 3) and matrix[1, 1] == 1.0
    index = [json.loads(x) for x in (tmp_path / "embeddings.jsonl").read_text().splitlines()]
    assert index[1] == {"trace_pk": 2, "model_name": "m@r", "row": 1}
    assert json.loads((tmp_path / "manifest.json").read_text())["warmup_minutes"] == 60
