"""A provider that only names a model: for replaying a job's recorded decisions without it.

A job's identity includes its model, so a replay must name the same one. A replay takes no
lease, so every decision is answered from its stored reply before a provider is asked. This
provider refuses if it ever is, so a replay can never buy a decision.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from orderwitness.providers.base import CallLimits, Message, Pricing, ProviderReply


class NotRecordedError(RuntimeError):
    """A replay asked for a decision that its record does not hold."""


class RecordedOnly:
    """The named model, answering nothing."""

    def __init__(self, model_id: str) -> None:
        self._model_id = model_id

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def pricing(self) -> Pricing:
        return Pricing()

    def count_tokens(self, messages: Sequence[Message], schema: Mapping[str, Any]) -> int:
        raise NotRecordedError(f"{self._model_id} is not running; only its record is replayed")

    def decide(
        self, messages: Sequence[Message], schema: Mapping[str, Any], limits: CallLimits
    ) -> ProviderReply:
        raise NotRecordedError(f"{self._model_id} is not running; only its record is replayed")
