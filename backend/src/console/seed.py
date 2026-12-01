"""시드 계정 스크립트 — 마이그레이션이 아니라 별도 실행(비밀번호를 파일에 남기지 않는다).

    uv run python -m src.console.seed                  # CONSOLE_ADMIN_* 로 생성·갱신
    uv run python -m src.console.seed --disable admin  # 비활성화 + 전체 세션 폐기

변수: `CONSOLE_ADMIN_USERNAME`(기본 admin) · `CONSOLE_ADMIN_PASSWORD`(필수, 12자 이상) ·
`CONSOLE_ADMIN_DISPLAY_NAME`(선택) — docs/ops/env-setup.md > Console.
"""

import argparse
import asyncio
import sys

from pydantic import SecretStr
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.console.auth.accounts import disable_account, upsert_account
from src.shared.config import BaseAppSettings
from src.shared.db import create_engine, utc_now


class SeedSettings(BaseAppSettings):
    console_admin_username: str = "admin"
    console_admin_password: SecretStr | None = None
    console_admin_display_name: str | None = None


async def run(args: argparse.Namespace, settings: SeedSettings) -> str:
    if not args.disable and settings.console_admin_password is None:
        raise ValueError("CONSOLE_ADMIN_PASSWORD is required")
    engine = create_engine(settings)
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session, session.begin():
            if args.disable:
                revoked = await disable_account(session, username=args.disable, now=utc_now())
                return f"disabled {args.disable} (revoked sessions: {revoked})"
            assert settings.console_admin_password is not None
            result = await upsert_account(
                session,
                username=settings.console_admin_username,
                password=settings.console_admin_password.get_secret_value(),
                display_name=settings.console_admin_display_name,
                now=utc_now(),
            )
            return f"{settings.console_admin_username}: {result.value}"
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="콘솔 시드 계정 생성·비활성화")
    parser.add_argument("--disable", metavar="USERNAME", help="계정을 비활성화하고 세션을 폐기")
    args = parser.parse_args(argv)
    try:
        print(asyncio.run(run(args, SeedSettings())))  # type: ignore[call-arg]
    except (ValueError, LookupError) as exc:
        # 비밀번호 원문은 메시지에 들어가지 않는다(검증 오류는 규칙만 말한다)
        print(f"seed failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
