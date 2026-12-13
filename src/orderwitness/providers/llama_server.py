"""Serve a pinned local model with llama.cpp on a private UNIX socket, and check it before use.

The server is started only on weights whose size and SHA-256 are the pin's. It listens on a
socket in a fresh directory only this user can open, never on a TCP port, and it runs with a
minimal environment, so no ``LLAMA_ARG_*`` variable can change its settings. Before the
model is used, the server must report the pin's build, chat template, context size, weights
and alias. Leaving the context stops the server and removes its directory.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import shutil
import signal
import socket
import subprocess
import tempfile
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import TracebackType
from typing import Any, BinaryIO

from orderwitness.providers.llama import (
    HttpReply,
    LlamaProvider,
    NotSentError,
    ProviderResponseError,
)
from orderwitness.providers.pins import LocalModelPin, verify_weights

MAX_ANSWER_BYTES = 4 << 20
"""Far above the largest answer: a 1,536-token reply, or a 6,656-token prompt tokenized."""
MAX_SOCKET_PATH = 100
"""macOS allows 104 bytes for a socket path, Linux 108."""
PASSED_ENVIRONMENT = ("PATH", "HOME", "TMPDIR")
POLL_S = 0.2
STOP_S = 10.0


class ServerStartError(Exception):
    """The model server did not start, or did not become ready in time."""


class ServerMismatchError(Exception):
    """The running server is not the pinned model."""


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: Path, timeout_s: float) -> None:
        super().__init__("localhost", timeout=timeout_s)
        self.socket_path = socket_path

    def connect(self) -> None:
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        connection.settimeout(self.timeout)
        try:
            connection.connect(str(self.socket_path))
        except OSError:
            connection.close()
            raise
        self.sock = connection


class UnixSocketTransport:
    """HTTP to a server on a UNIX socket. A failed connection means nothing was sent."""

    def __init__(self, socket_path: Path) -> None:
        self.socket_path = socket_path

    def post(self, path: str, body: Mapping[str, Any], timeout_s: float) -> HttpReply:
        return self._request("POST", path, json.dumps(body).encode(), timeout_s)

    def get(self, path: str, timeout_s: float) -> HttpReply:
        return self._request("GET", path, None, timeout_s)

    def _request(self, method: str, path: str, data: bytes | None, timeout_s: float) -> HttpReply:
        connection = _UnixConnection(self.socket_path, timeout_s)
        try:
            try:
                connection.connect()
            except OSError as error:
                raise NotSentError(f"nothing is listening on {self.socket_path.name}") from error
            headers = {"Content-Type": "application/json"} if data is not None else {}
            connection.request(method, path, body=data, headers=headers)
            response = connection.getresponse()
            answer = response.read(MAX_ANSWER_BYTES + 1)
            if len(answer) > MAX_ANSWER_BYTES:
                raise ProviderResponseError(f"the answer to {path} is larger than any reply")
            fields = {name.lower(): value for name, value in response.getheaders()}
            return HttpReply(status=response.status, body=answer, headers=fields)
        finally:
            connection.close()


def server_argv(
    command: Sequence[str], pin: LocalModelPin, weights: Path, socket_path: Path
) -> list[str]:
    """The server's command line: one slot, the pin's context, the socket, nothing online.

    Every layer goes to the GPU and nothing is fitted to free memory, so where the model runs,
    and so its arithmetic, never depends on what else the machine is doing.
    """
    return [
        *command,
        "--model",
        str(weights),
        "--host",
        str(socket_path),
        "--ctx-size",
        str(pin.context_tokens),
        "--parallel",
        "1",
        "--alias",
        pin.model_id,
        "--n-gpu-layers",
        "all",
        "--fit",
        "off",
        "--offline",
        "--no-webui",
        "--no-slots",
    ]


def check_props(props: Mapping[str, Any], pin: LocalModelPin, weights: Path) -> None:
    """Refuse a server whose own report differs from the pin in any part."""
    template = props.get("chat_template")
    settings = props.get("default_generation_settings")
    reported = {
        "build": props.get("build_info"),
        "chat template": hashlib.sha256(template.encode()).hexdigest()
        if isinstance(template, str)
        else None,
        "context size": settings.get("n_ctx") if isinstance(settings, Mapping) else None,
        "weights": props.get("model_path"),
        "alias": props.get("model_alias"),
        "slots": props.get("total_slots"),
    }
    expected = {
        "build": pin.runtime_build,
        "chat template": pin.chat_template_sha256,
        "context size": pin.context_tokens,
        "weights": str(weights),
        "alias": pin.model_id,
        "slots": 1,
    }
    differing = [name for name, value in expected.items() if reported[name] != value]
    if differing:
        raise ServerMismatchError(f"the server is not the pinned model: {', '.join(differing)}")


class LlamaServer:
    """A pinned model served for the length of a ``with`` block."""

    def __init__(
        self,
        pin: LocalModelPin,
        weights: Path,
        *,
        command: Sequence[str] = ("llama-server",),
        log: Path | None = None,
        startup_timeout_s: float = 120.0,
    ) -> None:
        self.pin = pin
        self.weights = weights
        self.command = tuple(command)
        self.log = log
        self.startup_timeout_s = startup_timeout_s
        self.process: subprocess.Popen[bytes] | None = None
        self.directory: Path | None = None
        self._log_handle: BinaryIO | None = None

    def __enter__(self) -> LlamaProvider:
        weights = verify_weights(self.weights, self.pin)
        self.directory = Path(tempfile.mkdtemp(prefix="ow-llama-"))
        try:
            socket_path = self.directory / "model.sock"
            if len(str(socket_path)) > MAX_SOCKET_PATH:
                raise ServerStartError(f"the socket path {socket_path} is too long")
            transport = UnixSocketTransport(socket_path)
            self._start(server_argv(self.command, self.pin, weights, socket_path))
            self._wait_ready(transport)
            props = transport.get("/props", 10.0)
            if props.status != 200:
                raise ServerStartError(f"the server's properties are unavailable ({props.status})")
            check_props(json.loads(props.body), self.pin, weights)
        except BaseException:
            self.close()
            raise
        return LlamaProvider(transport, self.pin)

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self.close()

    def _start(self, argv: list[str]) -> None:
        environment = {name: os.environ[name] for name in PASSED_ENVIRONMENT if name in os.environ}
        if self.log is not None:
            self._log_handle = self.log.open("ab")
        try:
            self.process = subprocess.Popen(  # noqa: S603  (argv built from the pin, no shell)
                argv,
                stdin=subprocess.DEVNULL,
                stdout=self._log_handle or subprocess.DEVNULL,
                stderr=subprocess.STDOUT,
                env=environment,
                start_new_session=True,
            )
        except OSError as error:
            raise ServerStartError(f"{argv[0]} could not be started") from error

    def _wait_ready(self, transport: UnixSocketTransport) -> None:
        if self.process is None:
            raise ServerStartError("the server was never started")
        deadline = time.monotonic() + self.startup_timeout_s
        while time.monotonic() < deadline:
            code = self.process.poll()
            if code is not None:
                raise ServerStartError(f"the server exited with status {code} before it was ready")
            try:
                if transport.get("/health", 2.0).status == 200:
                    return
            except (NotSentError, OSError, http.client.HTTPException):
                pass
            time.sleep(POLL_S)
        raise ServerStartError(f"the server was not ready within {self.startup_timeout_s:g} s")

    def close(self) -> None:
        """Stop the server's whole process group, then remove its directory."""
        process, self.process = self.process, None
        if process is not None and process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=STOP_S)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            except ProcessLookupError:
                pass
        if self._log_handle is not None:
            self._log_handle.close()
            self._log_handle = None
        directory, self.directory = self.directory, None
        if directory is not None:
            shutil.rmtree(directory, ignore_errors=True)
