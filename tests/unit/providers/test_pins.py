"""Local model pins: every part that decides a reply is in the model ID, and weights are checked."""

import hashlib
from pathlib import Path

import pytest
from pydantic import ValidationError

from orderwitness.providers.pins import QWEN_CODER_1_5B, LocalModelPin, WeightsError, verify_weights


def pinned(content: bytes, **changes: object) -> LocalModelPin:
    update = {"gguf_sha256": hashlib.sha256(content).hexdigest(), "gguf_bytes": len(content)}
    return QWEN_CODER_1_5B.model_copy(update=update | changes)


def test_the_model_id_names_the_model_and_digests_the_whole_pin() -> None:
    assert (
        QWEN_CODER_1_5B.model_id
        == f"qwen2.5-coder-1.5b-instruct-q4_k_m@{QWEN_CODER_1_5B.digest[:12]}"
    )


@pytest.mark.parametrize(
    "change",
    [
        {"runtime_build": "b11961-8642541b2"},
        {"chat_template_sha256": "0" * 64},
        {"temperature": 0.2},
        {"seed": 1},
        {"context_tokens": 16_384},
        {"revision": "0" * 40},
    ],
)
def test_any_change_to_the_pin_is_a_different_model(change: dict[str, object]) -> None:
    changed = LocalModelPin.model_validate(QWEN_CODER_1_5B.model_dump() | change)
    assert changed.model_id != QWEN_CODER_1_5B.model_id


def test_a_context_below_the_8k_profile_is_refused() -> None:
    with pytest.raises(ValidationError):
        LocalModelPin.model_validate(QWEN_CODER_1_5B.model_dump() | {"context_tokens": 4_096})


def test_the_pinned_weights_are_accepted(tmp_path: Path) -> None:
    weights = tmp_path / "model.gguf"
    weights.write_bytes(b"GGUF weights")
    assert verify_weights(weights, pinned(b"GGUF weights")) == weights.resolve()


def test_weights_of_another_size_or_content_are_refused(tmp_path: Path) -> None:
    weights = tmp_path / "model.gguf"
    weights.write_bytes(b"GGUF weights")
    with pytest.raises(WeightsError, match="bytes"):
        verify_weights(weights, pinned(b"GGUF weights, longer"))
    with pytest.raises(WeightsError, match="SHA-256"):
        verify_weights(weights, pinned(b"GGUF weightz"))


def test_missing_weights_are_refused(tmp_path: Path) -> None:
    with pytest.raises(WeightsError, match="no weights"):
        verify_weights(tmp_path / "absent.gguf", QWEN_CODER_1_5B)
