"""notification version kind

콘솔 알림 설정을 `versions`·`version_changes`의 별도 kind `notification`으로 저장한다
(erd.md > 5.2 `versions` 비고 · 7. 정합성 규칙 4, api.md > 7.2).
라우팅 정책(`routing`)과 섞으면 워커가 알림 설정을 정책 원본으로 읽는다(policies.md > 3.2).

Revision ID: 7c1f4a2b9d30
Revises: e65397e82191
Create Date: 2026-12-01

"""

from collections.abc import Sequence

from alembic import op

revision: str = "7c1f4a2b9d30"
down_revision: str | Sequence[str] | None = "e65397e82191"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD = "kind IN ('prompt','model','retrieval','judge_prompt','routing','pricing')"
_NEW = "kind IN ('prompt','model','retrieval','judge_prompt','routing','pricing','notification')"
_CHECKS = (("versions", "ck_versions_kind"), ("version_changes", "ck_version_changes_kind"))


def _replace(expr: str) -> None:
    for table, name in _CHECKS:
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, expr)


def upgrade() -> None:
    _replace(_NEW)


def downgrade() -> None:
    # notification 행이 남아 있으면 CHECK 재생성이 실패한다.
    # 이력은 지우지 않는다(policies.md > 3.3)
    _replace(_OLD)
