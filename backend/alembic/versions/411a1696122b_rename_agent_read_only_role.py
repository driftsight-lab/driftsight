"""rename agent read only role

에이전트 읽기 전용 계정 이름을 `aisv_ro`에서 `driftsight_ro`로 바꾼다(프로젝트 이름 통일, #131).

- 계정은 리비전 0e3ff8a88e42가 만든다. 적용된 리비전은 고치지 않고 이 리비전에서 이름만 바꾼다.
  이름을 바꿔도 OID가 같아 기존 권한(SELECT·기본 권한)은 그대로 유지된다.
- MD5로 저장된 비밀번호는 이름을 바꾸면 지워진다(PostgreSQL `ALTER ROLE ... RENAME`). 그래서
  마이그레이션 시점의 `AGENT_DB_DSN` 비밀번호를 다시 설정한다. 변수가 없거나 오프라인(`--sql`)이면
  설정하지 않는다 — 비밀값은 파일·SQL 출력에 남기지 않는다.
- 이미 바뀌었거나 옛 계정이 없으면 아무것도 하지 않는다.

Revision ID: 411a1696122b
Revises: 7c1f4a2b9d30
Create Date: 2026-12-01

"""

import os
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import make_url

from alembic import context, op

revision: str = "411a1696122b"
down_revision: str | Sequence[str] | None = "7c1f4a2b9d30"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_ROLE = "aisv_ro"
NEW_ROLE = "driftsight_ro"


def _agent_password() -> str | None:
    dsn = os.environ.get("AGENT_DB_DSN")
    if not dsn or context.is_offline_mode():
        return None
    return make_url(dsn).password


def _literal(value: str) -> str:
    """비밀번호 문자열을 SQL 리터럴로 안전하게 인용한다(ALTER ROLE은 바인드 파라미터 불가)."""
    return str(
        sa.literal(value, sa.String()).compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )


def _rename(src: str, dst: str) -> None:
    op.execute(
        f"DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname = '{src}') "
        f"AND NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{dst}') "
        f"THEN ALTER ROLE {src} RENAME TO {dst}; END IF; END $$"
    )
    password = _agent_password()
    if password:
        op.execute(f"ALTER ROLE {dst} LOGIN PASSWORD {_literal(password)}")


def upgrade() -> None:
    _rename(OLD_ROLE, NEW_ROLE)


def downgrade() -> None:
    _rename(NEW_ROLE, OLD_ROLE)
