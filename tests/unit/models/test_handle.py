import pytest
from pydantic import ValidationError

from orderwitness.models import PLACEBO, StateHandle
from orderwitness.models.handle import ATTR_PLACEBO, is_placebo, placebo_for


@pytest.mark.parametrize("name", ["TEST_ENV", "test_env", "_INTERNAL_FLAG", "FEATURE2"])
def test_parses_environment_handles(name: str) -> None:
    handle = StateHandle.parse(f"env:{name}")
    assert (handle.kind, handle.name) == ("env", name)
    assert str(handle) == f"env:{name}"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("TEST_ENV", "env:NAME"),
        ("file:/etc/passwd", "env:NAME"),
        ("env:", "identifier"),
        ("env:BAD-NAME", "identifier"),
        ("env:1ST", "identifier"),
        ("env:GITHUB_TOKEN", "credential"),
        ("env:db_password", "credential"),
        ("env:api_key", "credential"),
        ("env:COTTONTAIL_PASS", "credential"),
        ("env:DB_PASS", "credential"),
        ("env:PASSPHRASE", "credential"),
        ("env:DB_PWD", "credential"),
        ("env:PWD", "credential"),
        ("attr:settings:SMTP_PASS", "credential"),
        ("env:OW_SHAM_PLACEBO", "reserved for the sham"),
    ],
)
def test_rejects_malformed_secret_or_reserved_handles(text: str, message: str) -> None:
    with pytest.raises((ValueError, ValidationError), match=message):
        StateHandle.parse(text)


def test_placebo_is_a_valid_handle_for_internal_use() -> None:
    assert str(PLACEBO) == "env:OW_SHAM_PLACEBO"


@pytest.mark.parametrize(
    "name",
    [
        "vcdriver.config:_config",
        "test.data:header_descriptor",
        "djhug.settings:Settings._Settings__shared_state",
        "settings:enabled",
    ],
)
def test_parses_attribute_handles(name: str) -> None:
    handle = StateHandle.parse(f"attr:{name}")
    assert (handle.kind, handle.name) == ("attr", name)
    assert str(handle) == f"attr:{name}"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("attr:settings", "MODULE:QUALNAME"),
        ("attr:settings:", "MODULE:QUALNAME"),
        ("attr::enabled", "MODULE:QUALNAME"),
        ("attr:settings:enabled()", "MODULE:QUALNAME"),
        ("attr:settings:a..b", "MODULE:QUALNAME"),
        ("attr:os.path:join; import os", "MODULE:QUALNAME"),
        ("attr:" + "a" * 260 + ":b", "MODULE:QUALNAME"),
        ("attr:service.auth:API_TOKEN", "credential"),
        ("attr:secrets_store:values", "credential"),
        ("attr:ow_recorder:anything", "reserved for the recorder"),
    ],
)
def test_rejects_malformed_secret_or_reserved_attribute_handles(text: str, message: str) -> None:
    with pytest.raises((ValueError, ValidationError), match=message):
        StateHandle.parse(text)


def test_each_kind_has_its_own_placebo() -> None:
    env = StateHandle.parse("env:TEST_ENV")
    attr = StateHandle.parse("attr:settings:enabled")
    assert placebo_for(env) == PLACEBO
    assert placebo_for(attr) == ATTR_PLACEBO
    assert str(ATTR_PLACEBO) == "attr:ow_recorder:OW_SHAM_PLACEBO"
    assert is_placebo(PLACEBO)
    assert is_placebo(ATTR_PLACEBO)
    assert not is_placebo(attr)
