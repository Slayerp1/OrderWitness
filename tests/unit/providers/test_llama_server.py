"""Serving a pinned model: checked weights, a private socket, a server that must match the pin."""

import hashlib
import json
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

from orderwitness.providers.base import CallLimits
from orderwitness.providers.llama import NotSentError, ProviderResponseError
from orderwitness.providers.llama_server import (
    LlamaServer,
    ServerMismatchError,
    ServerStartError,
    UnixSocketTransport,
    check_props,
    server_argv,
)
from orderwitness.providers.pins import QWEN_CODER_1_5B, LocalModelPin, WeightsError
from tests.unit.providers.test_scripted import MESSAGES, SCHEMA, STOP

FAKE = Path(__file__).with_name("fake_llama_server.py")
TEMPLATE = "{% for message in messages %}{{ message.content }}{% endfor %}"
LIMITS = CallLimits(max_output_tokens=64, timeout_ms=5_000)


class Fake:
    """A fake server in its own directory, with weights the pin accepts."""

    def __init__(self, tmp_path: Path, **settings: Any) -> None:
        self.directory = tmp_path / "fake"
        self.directory.mkdir()
        shutil.copy(FAKE, self.directory / FAKE.name)
        self.weights = tmp_path / "model.gguf"
        self.weights.write_bytes(b"GGUF stand-in weights")
        self.pin = QWEN_CODER_1_5B.model_copy(
            update={
                "gguf_sha256": hashlib.sha256(b"GGUF stand-in weights").hexdigest(),
                "gguf_bytes": len(b"GGUF stand-in weights"),
                "chat_template_sha256": hashlib.sha256(TEMPLATE.encode()).hexdigest(),
            }
        )
        defaults = {"build_info": self.pin.runtime_build, "chat_template": TEMPLATE, "reply": STOP}
        (self.directory / "settings.json").write_text(json.dumps(defaults | settings))

    def server(self, pin: LocalModelPin | None = None, **options: Any) -> LlamaServer:
        command = (sys.executable, "-I", str(self.directory / FAKE.name))
        return LlamaServer(pin or self.pin, self.weights, command=command, **options)

    @property
    def seen(self) -> dict[str, Any]:
        result: dict[str, Any] = json.loads((self.directory / "seen.json").read_text())
        return result


def props(pin: LocalModelPin, weights: Path, **changes: Any) -> dict[str, Any]:
    reported = {
        "build_info": pin.runtime_build,
        "chat_template": TEMPLATE,
        "model_path": str(weights),
        "model_alias": pin.model_id,
        "total_slots": 1,
        "default_generation_settings": {"n_ctx": pin.context_tokens},
    }
    return reported | changes


def test_the_server_listens_only_on_its_socket_with_one_slot_and_the_pins_context() -> None:
    argv = server_argv(("llama-server",), QWEN_CODER_1_5B, Path("/w.gguf"), Path("/d/model.sock"))
    flags = dict(zip(argv[1::2], argv[2::2], strict=False))
    assert flags["--host"] == "/d/model.sock"
    assert (flags["--ctx-size"], flags["--parallel"]) == ("8192", "1")
    assert flags["--alias"] == QWEN_CODER_1_5B.model_id
    assert (flags["--n-gpu-layers"], flags["--fit"]) == ("all", "off")
    assert "--port" not in argv
    assert {"--offline", "--no-webui", "--no-slots"} <= set(argv)


@pytest.mark.parametrize(
    ("change", "named"),
    [
        ({"build_info": "b11961-8642541b2"}, "build"),
        ({"chat_template": TEMPLATE + " "}, "chat template"),
        ({"chat_template": None}, "chat template"),
        ({"default_generation_settings": {"n_ctx": 4096}}, "context size"),
        ({"default_generation_settings": None}, "context size"),
        ({"model_path": "/other.gguf"}, "weights"),
        ({"model_alias": "probe-model"}, "alias"),
        ({"total_slots": 2}, "slots"),
    ],
)
def test_a_server_differing_from_the_pin_in_any_part_is_refused(
    change: dict[str, Any], named: str
) -> None:
    pin = QWEN_CODER_1_5B.model_copy(
        update={"chat_template_sha256": hashlib.sha256(TEMPLATE.encode()).hexdigest()}
    )
    check_props(props(pin, Path("/w.gguf")), pin, Path("/w.gguf"))
    with pytest.raises(ServerMismatchError, match=named):
        check_props(props(pin, Path("/w.gguf"), **change), pin, Path("/w.gguf"))


def test_nothing_listening_means_nothing_was_sent(tmp_path: Path) -> None:
    with pytest.raises(NotSentError):
        UnixSocketTransport(tmp_path / "absent.sock").post("/tokenize", {}, 1.0)


def test_a_pinned_server_answers_and_is_gone_after_the_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLAMA_ARG_CHAT_TEMPLATE", "chatml")
    monkeypatch.setenv("OW_SECRET_CANARY", "do-not-pass")
    fake = Fake(tmp_path, loading_polls=3)
    server = fake.server()
    with server as provider:
        directory = server.directory
        assert directory is not None
        assert directory.stat().st_mode & 0o077 == 0
        reply = provider.decide(MESSAGES, SCHEMA, LIMITS)
        assert (reply.text, reply.model_id) == (STOP, fake.pin.model_id)
        assert reply.usage.input_tokens == provider.count_tokens(MESSAGES, SCHEMA)
        process = server.process
        assert process is not None
    assert process.poll() is not None
    assert not directory.exists()
    assert not [name for name in fake.seen["env"] if name.startswith(("LLAMA_", "OW_"))]
    assert fake.seen["argv"][fake.seen["argv"].index("--model") + 1] == str(fake.weights.resolve())


def test_weights_that_are_not_the_pins_never_start_a_server(tmp_path: Path) -> None:
    fake = Fake(tmp_path)
    fake.weights.write_bytes(b"GGUF stand-in weightz")
    with pytest.raises(WeightsError), fake.server():
        pass
    assert not (fake.directory / "seen.json").exists()


def test_a_server_that_is_not_the_pinned_model_is_stopped(tmp_path: Path) -> None:
    fake = Fake(tmp_path, build_info="b11961-8642541b2")
    server = fake.server()
    with pytest.raises(ServerMismatchError, match="build"), server:
        pass
    assert (server.process, server.directory) == (None, None)


def test_a_server_that_exits_before_it_is_ready_is_reported(tmp_path: Path) -> None:
    with pytest.raises(ServerStartError, match="status 3"), Fake(tmp_path, mode="exit").server():
        pass


def test_a_server_never_ready_is_stopped_at_the_startup_limit(tmp_path: Path) -> None:
    server = Fake(tmp_path, mode="hang").server(startup_timeout_s=1.0)
    with pytest.raises(ServerStartError, match="not ready"), server:
        pass
    assert server.process is None


def test_an_answer_larger_than_any_reply_is_refused(tmp_path: Path) -> None:
    with Fake(tmp_path, mode="huge").server() as provider, pytest.raises(ProviderResponseError):
        provider.decide(MESSAGES, SCHEMA, LIMITS)


def test_the_server_log_is_kept_where_asked(tmp_path: Path) -> None:
    log = tmp_path / "server.log"
    with Fake(tmp_path).server(log=log):
        pass
    assert log.exists()
