"""A stand-in model that answers from a script: the mock provider every commit runs against.

It makes no decisions of its own. Each call takes the next step of its script, a reply or
a failure to raise, and every request is recorded so a test can check what was sent. Its
token count is a fixed rule, one token per four UTF-8 bytes rounded up plus four per
message, so a test can predict every charge. The rule says nothing about a real model.
"""

from __future__ import annotations

import json
from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from orderwitness.providers.base import (
    CallLimits,
    FinishReason,
    Message,
    Pricing,
    ProviderReply,
    Usage,
)

BYTES_PER_TOKEN = 4
PER_MESSAGE_TOKENS = 4
STAND_IN_MODEL = "scripted-stand-in"


def tokens(text: str) -> int:
    """The stand-in's token count of ``text``."""
    return -(-len(text.encode()) // BYTES_PER_TOKEN)


@dataclass(frozen=True)
class Reply:
    """A scripted answer. Its overrides make the stand-in misreport, as a broken provider might."""

    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    model_id: str | None = None


@dataclass(frozen=True)
class Fail:
    """A scripted failure, raised instead of answering."""

    error: Exception


Step = Reply | Fail | str
"""One call's answer; a plain string is a reply."""


@dataclass(frozen=True)
class Request:
    """One call, as the stand-in received it."""

    messages: tuple[Message, ...]
    schema: Mapping[str, Any]
    limits: CallLimits


class ScriptExhaustedError(RuntimeError):
    """The stand-in was called more often than its script allows."""


class ScriptedProvider:
    """Answers each call with the next step of its script."""

    def __init__(
        self,
        script: Iterable[Step],
        *,
        model_id: str = STAND_IN_MODEL,
        pricing: Pricing | None = None,
    ) -> None:
        self._script: deque[Step] = deque(script)
        self._model_id = model_id
        self._pricing = pricing or Pricing()
        self.requests: list[Request] = []

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def pricing(self) -> Pricing:
        return self._pricing

    @property
    def unanswered(self) -> int:
        """Steps of the script not yet used."""
        return len(self._script)

    def count_tokens(self, messages: Sequence[Message], schema: Mapping[str, Any]) -> int:
        prompt = sum(PER_MESSAGE_TOKENS + tokens(message.content) for message in messages)
        return prompt + tokens(json.dumps(schema, sort_keys=True, separators=(",", ":")))

    def decide(
        self, messages: Sequence[Message], schema: Mapping[str, Any], limits: CallLimits
    ) -> ProviderReply:
        self.requests.append(Request(tuple(messages), dict(schema), limits))
        if not self._script:
            raise ScriptExhaustedError(f"the script has no step for call {len(self.requests)}")
        step = self._script.popleft()
        if isinstance(step, Fail):
            raise step.error
        reply = Reply(step) if isinstance(step, str) else step
        text, finish = reply.text, FinishReason.STOP
        if tokens(text) > limits.max_output_tokens:
            cut = text.encode()[: limits.max_output_tokens * BYTES_PER_TOKEN]
            text, finish = cut.decode(errors="ignore"), FinishReason.LENGTH
        usage = Usage(
            input_tokens=(
                self.count_tokens(messages, schema)
                if reply.input_tokens is None
                else reply.input_tokens
            ),
            output_tokens=tokens(text) if reply.output_tokens is None else reply.output_tokens,
        )
        return ProviderReply(
            text=text,
            usage=usage,
            finish=finish,
            request_id=f"scripted-{len(self.requests)}",
            model_id=reply.model_id or self._model_id,
        )
