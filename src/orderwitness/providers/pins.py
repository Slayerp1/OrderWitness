"""Local models pinned by everything that decides their replies, checked before any use.

A local model's replies depend on its weights, the runtime that runs them, the chat template
that turns messages into a prompt, the context size and the decoding parameters. A pin names
all of them. Its model ID carries a digest of the whole pin, so a change to any part is a
different model, and switching models starts a distinct run. The weights are checked byte
for byte before a server is started on them; they are downloaded by the user and never
redistributed.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from pydantic import Field

from orderwitness.models.base import StrictModel
from orderwitness.providers.base import CONTEXT_TOKENS

HEX40 = r"^[0-9a-f]{40}$"
HEX64 = r"^[0-9a-f]{64}$"
CHUNK_BYTES = 1 << 20


class WeightsError(Exception):
    """The weights file is missing, or is not the file the pin names."""


class LocalModelPin(StrictModel):
    """One local model, exactly: weights, runtime build, chat template and decoding."""

    name: str = Field(pattern=r"^[a-z0-9][a-z0-9.\-]{0,63}$")
    source: str = Field(min_length=1, max_length=200)
    """Where the weights are published, for example a Hugging Face repository."""
    revision: str = Field(pattern=HEX40)
    """The source's commit the weights were taken from."""
    file: str = Field(pattern=r"^[A-Za-z0-9._\-]{1,200}\.gguf$")
    quantization: str = Field(pattern=r"^[A-Z0-9_]{2,16}$")
    gguf_sha256: str = Field(pattern=HEX64)
    gguf_bytes: int = Field(gt=0)
    license: str = Field(min_length=1, max_length=64)
    runtime_build: str = Field(pattern=r"^b[0-9]+-[0-9a-f]{7,40}$")
    """The llama.cpp build the server must report, as ``b<number>-<commit>``."""
    chat_template_sha256: str = Field(pattern=HEX64)
    """The chat template the server must report it uses, by digest."""
    context_tokens: int = Field(default=CONTEXT_TOKENS, ge=CONTEXT_TOKENS)
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    seed: int = Field(default=0, ge=0, lt=1 << 32)

    @property
    def digest(self) -> str:
        text = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(text.encode()).hexdigest()

    @property
    def model_id(self) -> str:
        """The name and quantization people read, and a digest of everything else."""
        return f"{self.name}-{self.quantization.lower()}@{self.digest[:12]}"


def verify_weights(path: Path, pin: LocalModelPin) -> Path:
    """The resolved path of ``path``, once its size and SHA-256 are the pin's."""
    try:
        resolved = path.resolve(strict=True)
        size = resolved.stat().st_size
    except OSError as error:
        raise WeightsError(f"no weights at {path}") from error
    if size != pin.gguf_bytes:
        raise WeightsError(f"{path.name} has {size} bytes; the pin says {pin.gguf_bytes}")
    sha = hashlib.sha256()
    with resolved.open("rb") as handle:
        while chunk := handle.read(CHUNK_BYTES):
            sha.update(chunk)
    if sha.hexdigest() != pin.gguf_sha256:
        raise WeightsError(f"{path.name} is not the pinned file: its SHA-256 differs")
    return resolved


QWEN_CODER_1_5B = LocalModelPin(
    name="qwen2.5-coder-1.5b-instruct",
    source="huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF",
    revision="f86cb2c1fa58255f8052cc32aeede1b7482d4361",
    file="qwen2.5-coder-1.5b-instruct-q4_k_m.gguf",
    quantization="Q4_K_M",
    gguf_sha256="cc324af070c2ecbfd324a30884d2f951a7ff756aba85cb811a6ec436933bb046",
    gguf_bytes=1_117_320_768,
    license="Apache-2.0",
    runtime_build="b11960-8642541b2",
    chat_template_sha256="4e9918361c284a93880606d182d64da6a9fe97cdc1f5c5a78c1c8840444246fc",
)
"""The small comparator: the blueprint's low-memory model, run first on an 8 GB machine."""

PINS = {pin.name: pin for pin in (QWEN_CODER_1_5B,)}
"""Every pinned local model, by name."""
