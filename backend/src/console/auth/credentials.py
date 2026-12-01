"""비밀번호·세션 토큰 처리 — policies.md > 1.1 · 1.2 · 1.4.

- 비밀번호: argon2id 해시(`$argon2id$...`, test-plan 8.4-4)
- 세션 토큰: 256비트 난수를 쿠키에 원문으로, DB에는 `CONSOLE_SECRET_KEY`를 키로 한
  HMAC-SHA256 hex만 저장한다. DB가 유출돼도 키 없이는 토큰을 대조할 수 없다
  (policies.md > 1.4 세션 서명 키)
"""

import hashlib
import hmac
import re
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

USERNAME_PATTERN = re.compile(r"^[a-z0-9_]{3,50}$")  # policies.md > 1.1 아이디 규칙
PASSWORD_MIN_LENGTH = 12

_hasher = PasswordHasher()  # 기본 type = argon2id


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


# 아이디가 없을 때도 같은 비용으로 검증해 응답 시간으로 계정 존재를 드러내지 않는다
_DUMMY_HASH = _hasher.hash(secrets.token_hex(16))


def burn_verification(password: str) -> None:
    verify_password(_DUMMY_HASH, password)


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str, key: str) -> str:
    return hmac.new(key.encode("utf-8"), token.encode("utf-8"), hashlib.sha256).hexdigest()
