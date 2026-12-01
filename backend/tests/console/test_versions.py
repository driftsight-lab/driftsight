"""버전 응답 조립 — api.md 4.2 config 2KB 자르기."""

from src.console.versions.service import CONFIG_MAX_BYTES, clip_config


def test_small_config_is_object() -> None:
    assert clip_config({"a": 1}) == ({"a": 1}, False)


def test_large_config_is_clipped_string_on_char_boundary() -> None:
    config = {"prompt": "가" * 2000}  # UTF-8 3바이트 문자

    clipped, truncated = clip_config(config)

    assert truncated is True
    assert isinstance(clipped, str)
    assert len(clipped.encode("utf-8")) <= CONFIG_MAX_BYTES
    assert clipped.startswith('{"prompt": "가')
