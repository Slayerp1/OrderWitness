"""The provider contract: what a model is asked, what it reports back, and how it may fail.

A provider is pinned to one model and one price. It counts a prompt's tokens as it will bill
them, and it reports what a call actually used. Its reply is raw text that the registry
judges like any other model output; nothing here trusts it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import Any, Protocol

from pydantic import Field

from orderwitness.models.base import StrictModel

CONTEXT_TOKENS = 8_192
"""The blueprint's 8k profile, kept for every model, local or hosted, so policies compare."""
MAX_OUTPUT_TOKENS = 1_536
"""The most one decision may write: the profile's output and headroom."""
MAX_INPUT_TOKENS = CONTEXT_TOKENS - MAX_OUTPUT_TOKENS
"""The longest prompt one call may send, schema included."""
MIN_OUTPUT_TOKENS = 32
"""Below this, a reply could not hold a decision, so no call is made."""
DECISION_TIMEOUT_MS = 120_000
"""The longest one call may take; a call never runs past the search deadline either."""


class Role(StrEnum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"


class Message(StrictModel):
    role: Role
    content: str


class CallLimits(StrictModel):
    """What one call may produce and how long it may take."""

    max_output_tokens: int = Field(ge=1, le=MAX_OUTPUT_TOKENS)
    timeout_ms: int = Field(ge=1)


class Usage(StrictModel):
    """The tokens a provider reports for one call."""

    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)


class Pricing(StrictModel):
    """A model's price in micro-dollars per million tokens; a local model costs nothing."""

    input_microusd_per_mtok: int = Field(default=0, ge=0)
    output_microusd_per_mtok: int = Field(default=0, ge=0)

    def cost(self, input_tokens: int, output_tokens: int) -> int:
        """The price of a call in micro-dollars, rounded up so a reservation always covers it."""
        total = (
            input_tokens * self.input_microusd_per_mtok
            + output_tokens * self.output_microusd_per_mtok
        )
        return -(-total // 1_000_000)


class FinishReason(StrEnum):
    STOP = "stop"
    """The model ended its reply."""
    LENGTH = "length"
    """The output cap cut the reply short."""


class ProviderReply(StrictModel):
    """One call's answer, as the provider reported it."""

    text: str
    """The reply, never trusted: the registry judges it."""
    usage: Usage
    finish: FinishReason
    request_id: str = Field(min_length=1, max_length=200)
    model_id: str = Field(min_length=1, max_length=200)
    """The model that actually answered, which may not be the one requested."""


class TransientProviderError(Exception):
    """The provider said it did not process the request: rate-limited or overloaded.

    Only this error may be retried inside a reservation. Any other failure during a call
    means the request may have been processed, and billed.
    """

    def __init__(self, message: str, *, retry_after_ms: int | None = None) -> None:
        super().__init__(message)
        if retry_after_ms is not None and retry_after_ms < 0:
            raise ValueError("retry_after_ms cannot be negative")
        self.retry_after_ms = retry_after_ms


class Provider(Protocol):
    """One model behind one contract. Switching models starts a distinct run."""

    @property
    def model_id(self) -> str: ...

    @property
    def pricing(self) -> Pricing: ...

    def count_tokens(self, messages: Sequence[Message], schema: Mapping[str, Any]) -> int:
        """The prompt's input tokens, exactly as a call with it would be billed, or more."""
        ...

    def decide(
        self, messages: Sequence[Message], schema: Mapping[str, Any], limits: CallLimits
    ) -> ProviderReply:
        """Ask for one decision shaped by ``schema``, within ``limits``."""
        ...
