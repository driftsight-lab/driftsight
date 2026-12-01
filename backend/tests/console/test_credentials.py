"""비밀번호 해시·세션 토큰 — policies.md > 1.2 · 1.4."""

import pytest

from src.console.auth.accounts import validate_credentials
from src.console.auth.credentials import (
    hash_password,
    new_session_token,
    token_hash,
    verify_password,
)


def test_password_hash_is_argon2id_and_verifies() -> None:
    hashed = hash_password("correct horse battery")

    assert hashed.startswith("$argon2id$")
    assert verify_password(hashed, "correct horse battery")
    assert not verify_password(hashed, "wrong password!!")
    assert not verify_password("not-a-hash", "correct horse battery")


def test_session_token_is_random_and_hash_is_keyed_sha256_hex() -> None:
    a, b = new_session_token(), new_session_token()

    key = "k" * 32
    assert a != b
    assert len(token_hash(a, key)) == 64
    assert token_hash(a, key) == token_hash(a, key)
    assert token_hash(a, key) != token_hash(a, "z" * 32)
    assert a not in token_hash(a, key)


@pytest.mark.parametrize(
    ("username", "password"),
    [("ab", "x" * 12), ("Admin", "x" * 12), ("admin-1", "x" * 12), ("admin", "x" * 11)],
)
def test_credentials_rules(username: str, password: str) -> None:
    with pytest.raises(ValueError):
        validate_credentials(username, password)


def test_credentials_ok() -> None:
    validate_credentials("admin_01", "x" * 12)
