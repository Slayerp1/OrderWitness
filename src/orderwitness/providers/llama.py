"""A local model served by llama.cpp, behind the provider contract.

The adapter speaks to a llama.cpp server through a transport and trusts nothing it says.
Tokens are counted the way the server bills them: the chat template is applied by the
server, then the prompt is tokenized by the server. The decision schema is sent as a
response format, which llama.cpp compiles to a grammar, so it constrains the reply's syntax
without adding prompt tokens. Decoding follows the pin (temperature and seed) and the prompt
cache is off, so the same request gives the same reply.

A server that cannot be reached, or that says it is loading or busy (503, 429), did not
process the request: that is a transient error. Any other refusal, a reply that cannot be
read, or a connection lost mid-call may have been processed, and is raised as such.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import ValidationError

from orderwitness.providers.base import (
    CallLimits,
    FinishReason,
    Message,
    Pricing,
    ProviderReply,
    TransientProviderError,
    Usage,
)
from orderwitness.providers.pins import LocalModelPin

COUNT_TIMEOUT_S = 10.0
TRANSIENT_STATUSES = frozenset({429, 503})
FINISHES = {"stop": FinishReason.STOP, "length": FinishReason.LENGTH}


@dataclass(frozen=True)
class HttpReply:
    status: int
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)
    """Header names in lower case."""


class NotSentError(OSError):
    """The transport could not reach the server, so nothing was sent."""


class Transport(Protocol):
    """Requests to one llama.cpp server. Raises NotSentError when nothing could be sent."""

    def post(self, path: str, body: Mapping[str, Any], timeout_s: float) -> HttpReply: ...


class ProviderRequestError(Exception):
    """The server refused the request. Its answer may echo the prompt, so it is not kept."""


class ProviderResponseError(Exception):
    """The server's answer cannot be read as a reply."""


def wire(messages: Sequence[Message]) -> list[dict[str, str]]:
    return [{"role": message.role.value, "content": message.content} for message in messages]


def retry_after_ms(headers: Mapping[str, str]) -> int | None:
    """A ``Retry-After`` in whole seconds, as milliseconds; anything else is ignored."""
    value = headers.get("retry-after", "").strip()
    return int(value) * 1_000 if value.isdigit() else None


class LlamaProvider:
    """One pinned model on one llama.cpp server. A local model costs nothing per token."""

    def __init__(self, transport: Transport, pin: LocalModelPin) -> None:
        self.transport = transport
        self.pin = pin

    @property
    def model_id(self) -> str:
        return self.pin.model_id

    @property
    def pricing(self) -> Pricing:
        return Pricing()

    def count_tokens(self, messages: Sequence[Message], schema: Mapping[str, Any]) -> int:
        """The prompt the server builds from ``messages``, in the server's own tokens.

        The schema becomes a grammar, not prompt text, so it adds no tokens.
        """
        templated = self._read(self._post("/apply-template", {"messages": wire(messages)}))
        prompt = templated.get("prompt")
        if not isinstance(prompt, str):
            raise ProviderResponseError("the server returned no templated prompt")
        body = {"content": prompt, "add_special": True, "parse_special": True}
        tokenized = self._read(self._post("/tokenize", body)).get("tokens")
        if not isinstance(tokenized, list):
            raise ProviderResponseError("the server returned no tokens")
        return len(tokenized)

    def decide(
        self, messages: Sequence[Message], schema: Mapping[str, Any], limits: CallLimits
    ) -> ProviderReply:
        body = {
            "messages": wire(messages),
            "max_tokens": limits.max_output_tokens,
            "temperature": self.pin.temperature,
            "seed": self.pin.seed,
            "cache_prompt": False,
            "stream": False,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "decision", "schema": dict(schema)},
            },
        }
        answer = self._post("/v1/chat/completions", body, limits.timeout_ms / 1_000)
        data = self._read(answer)
        try:
            choice = data["choices"][0]
            return ProviderReply(
                text=choice["message"]["content"],
                usage=Usage(
                    input_tokens=data["usage"]["prompt_tokens"],
                    output_tokens=data["usage"]["completion_tokens"],
                ),
                finish=FINISHES[choice["finish_reason"]],
                request_id=data["id"],
                model_id=data["model"],
            )
        except (KeyError, IndexError, TypeError, ValidationError) as error:
            raise ProviderResponseError("the server's answer is not a chat completion") from error

    def _post(
        self, path: str, body: Mapping[str, Any], timeout_s: float = COUNT_TIMEOUT_S
    ) -> HttpReply:
        try:
            answer = self.transport.post(path, body, timeout_s)
        except NotSentError as error:
            raise TransientProviderError("the model server could not be reached") from error
        if answer.status in TRANSIENT_STATUSES:
            raise TransientProviderError(
                f"the model server is busy ({answer.status})",
                retry_after_ms=retry_after_ms(answer.headers),
            )
        if answer.status != 200:
            raise ProviderRequestError(f"the model server refused {path} ({answer.status})")
        return answer

    @staticmethod
    def _read(answer: HttpReply) -> dict[str, Any]:
        try:
            data = json.loads(answer.body)
        except ValueError as error:
            raise ProviderResponseError("the server's answer is not JSON") from error
        if not isinstance(data, dict):
            raise ProviderResponseError("the server's answer is not a JSON object")
        return data
