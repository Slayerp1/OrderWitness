"""Model decisions paid for through the ledger, each reply kept on disk (ADR 0014).

Every call is one decision attempt. Its worst case (the measured prompt, the output cap and
their price) is reserved, and the attempt dispatched, before the provider is called. The
reply is written durably, then committed at the usage the provider reported. A failure
during the call may have been billed, so the attempt is charged its worst case.

A decision committed earlier is never bought again. A run that derives the same request at
the same step after a crash is answered from the stored reply, at no new cost, so a crash
cannot buy a second sample from the model.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import Field

from orderwitness.ledger.budget import Charge
from orderwitness.ledger.durable import DurableStore, ReceiptStoreError
from orderwitness.ledger.errors import AttemptError, BudgetExceededError, LedgerError
from orderwitness.ledger.records import (
    OPEN_ATTEMPT_STATES,
    Attempt,
    AttemptKind,
    AttemptState,
    Lease,
    canonical_json,
    digest,
)
from orderwitness.ledger.store import Ledger
from orderwitness.models.base import StrictModel
from orderwitness.providers.base import (
    DECISION_TIMEOUT_MS,
    MAX_INPUT_TOKENS,
    MAX_OUTPUT_TOKENS,
    MIN_OUTPUT_TOKENS,
    CallLimits,
    FinishReason,
    Message,
    Provider,
    Usage,
)


class PromptTooLongError(LedgerError):
    """The prompt does not fit one call; the context pack must shorten it first."""

    code = "BUDGET"


class ProviderContractError(LedgerError):
    """The provider reported more than was reserved for the call."""

    code = "PROVIDER"


class ModelSwitchedError(LedgerError):
    """Another model answered than the one the run is pinned to: that would be another run."""

    code = "STALE"


class DecisionOutcome(StrEnum):
    REPLIED = "replied"
    """The provider answered; the registry has yet to judge the reply."""


class DecisionReceipt(StrictModel):
    """One call as the ledger paid for it. It holds the model's reply, so it stays local."""

    key: str
    """The attempt's dispatch key, so no two attempts ever store the same receipt."""
    request_digest: str
    pinned_model: str
    outcome: DecisionOutcome
    text: str = ""
    finish: FinishReason | None = None
    usage: Usage = Usage()
    api_microusd: int = Field(default=0, ge=0)
    request_id: str | None = None
    answered_by: str | None = None
    """The model that answered, as the provider reported it."""
    wall_ms: int = Field(ge=0)

    @property
    def actual(self) -> Charge:
        """What the call cost: one decision and the tokens the provider reported."""
        return Charge(
            decisions=1,
            input_tokens=self.usage.input_tokens,
            output_tokens=self.usage.output_tokens,
            api_microusd=self.api_microusd,
        )


class DecisionStore(DurableStore[DecisionReceipt]):
    """The model's replies: one file per decision attempt, written durably beside the ledger."""

    def __init__(self, directory: Path) -> None:
        super().__init__(directory, DecisionReceipt)


def request_digest(model_id: str, messages: Sequence[Message], schema: Mapping[str, Any]) -> str:
    """What was asked, and of which model: the same request at the same step is one decision."""
    asked = {
        "model": model_id,
        "messages": [message.model_dump(mode="json") for message in messages],
        "schema": schema,
    }
    return digest(canonical_json(asked))


def decision_key(run_id: str, index: int, request: str, attempt: int = 1) -> str:
    """The dispatch key of a run's ``index``-th decision, and of its retries after a loss."""
    base = f"{run_id}/decision/{index}/{request[:16]}"
    return base if attempt == 1 else f"{base}#{attempt}"


@dataclass(frozen=True)
class Decided:
    """A decision's reply, and whether it was bought now or answered from its receipt."""

    key: str
    receipt: DecisionReceipt
    reused: bool


class MeteredDecisions:
    """A provider whose every call is reserved, dispatched and committed in the ledger.

    Without a lease nothing is reserved: every decision must be answered from a reply an
    earlier run committed.
    """

    def __init__(
        self,
        provider: Provider,
        ledger: Ledger,
        store: DecisionStore,
        *,
        run_id: str,
        lease: Lease | None,
        ttl_ms: int,
        max_input_tokens: int = MAX_INPUT_TOKENS,
        max_output_tokens: int = MAX_OUTPUT_TOKENS,
        timeout_ms: int = DECISION_TIMEOUT_MS,
    ) -> None:
        if lease is not None and lease.run_id != run_id:
            raise ValueError("the lease is for another run")
        if not 1 <= max_input_tokens <= MAX_INPUT_TOKENS:
            raise ValueError(f"one call may send at most {MAX_INPUT_TOKENS} input tokens")
        if not MIN_OUTPUT_TOKENS <= max_output_tokens <= MAX_OUTPUT_TOKENS:
            raise ValueError(
                f"one call may write {MIN_OUTPUT_TOKENS} to {MAX_OUTPUT_TOKENS} output tokens"
            )
        if timeout_ms < 1:
            raise ValueError("the call timeout must be positive")
        self.provider = provider
        self.ledger = ledger
        self.store = store
        self.run_id = run_id
        self.lease = lease
        self.ttl_ms = ttl_ms
        self.max_input_tokens = max_input_tokens
        self.max_output_tokens = max_output_tokens
        self.timeout_ms = timeout_ms
        self.reused: list[int] = []
        """Steps answered from a stored reply."""
        self.paid: list[str] = []
        """Dispatch keys of the calls this instance reserved and made."""
        self._index = 0

    def decide(self, messages: Sequence[Message], schema: Mapping[str, Any]) -> Decided:
        """The next step's decision, from its stored reply if it was committed before."""
        index = self._index
        self._index += 1
        request = request_digest(self.provider.model_id, messages, schema)
        attempt = 1
        while True:
            key = decision_key(self.run_id, index, request, attempt)
            try:
                existing = self.ledger.attempt(key)
            except AttemptError:
                break
            if existing.state is AttemptState.COMMITTED:
                return _checked(self._stored(index, key, existing))
            if existing.state in OPEN_ATTEMPT_STATES:
                raise LedgerError(f"attempt {key} is still {existing.state}; resume the run first")
            attempt += 1
        if self.lease is None:
            raise ReceiptStoreError(
                f"decision {index} was never committed, and nothing may be spent"
            )
        return _checked(self._paid(self.lease, key, request, messages, schema))

    def _stored(self, index: int, key: str, attempt: Attempt) -> Decided:
        stored = self.store.get(key)
        if stored is None:
            raise ReceiptStoreError(f"the reply committed for {key} is missing")
        found, receipt = stored
        if found != attempt.receipt_digest:
            raise ReceiptStoreError(f"the reply stored for {key} is not the one committed")
        self.reused.append(index)
        return Decided(key=key, receipt=receipt, reused=True)

    def _paid(
        self,
        lease: Lease,
        key: str,
        request: str,
        messages: Sequence[Message],
        schema: Mapping[str, Any],
    ) -> Decided:
        measured = self.provider.count_tokens(messages, schema)
        if measured > self.max_input_tokens:
            raise PromptTooLongError(
                f"the prompt measures {measured} tokens; one call may send {self.max_input_tokens}"
            )
        lease = self.lease = self.ledger.renew(lease, ttl_ms=self.ttl_ms)
        run = self.ledger.run(self.run_id)
        cap = min(self.max_output_tokens, run.remaining.output_tokens)
        if cap < MIN_OUTPUT_TOKENS:
            raise BudgetExceededError(
                f"{run.remaining.output_tokens} output tokens remain;"
                f" a decision needs {MIN_OUTPUT_TOKENS}",
                ("output_tokens",),
            )
        pricing = self.provider.pricing
        worst = Charge.decision(
            input_tokens=measured, max_output_tokens=cap, api_microusd=pricing.cost(measured, cap)
        )
        self.ledger.reserve(
            lease, key=key, kind=AttemptKind.DECISION, action_digest=request, worst=worst
        )
        self.ledger.dispatch(lease, key)
        started = self.ledger.now()
        limits = CallLimits(
            max_output_tokens=cap,
            timeout_ms=max(1, min(self.timeout_ms, run.search_deadline_ms - started)),
        )
        try:
            reply = self.provider.decide(messages, schema, limits)
        except BaseException:
            self.ledger.lose(lease, key)
            raise
        used = reply.usage
        if used.input_tokens > measured or used.output_tokens > cap:
            self.ledger.lose(lease, key)
            raise ProviderContractError(
                f"the provider reported {used.input_tokens} input and {used.output_tokens}"
                f" output tokens; {measured} and {cap} were reserved"
            )
        receipt = DecisionReceipt(
            key=key,
            request_digest=request,
            pinned_model=self.provider.model_id,
            outcome=DecisionOutcome.REPLIED,
            text=reply.text,
            finish=reply.finish,
            usage=used,
            api_microusd=pricing.cost(used.input_tokens, used.output_tokens),
            request_id=reply.request_id,
            answered_by=reply.model_id,
            wall_ms=max(0, self.ledger.now() - started),
        )
        stored = self.store.put(key, receipt)
        self.ledger.commit(lease, key, actual=receipt.actual, receipt_digest=stored)
        self.paid.append(key)
        return Decided(key=key, receipt=receipt, reused=False)


def _checked(decided: Decided) -> Decided:
    """Refuse a reply another model wrote; it is paid for, but it belongs to another run."""
    receipt = decided.receipt
    if receipt.outcome is DecisionOutcome.REPLIED and receipt.answered_by != receipt.pinned_model:
        raise ModelSwitchedError(
            f"{receipt.answered_by} answered decision {decided.key};"
            f" the run is pinned to {receipt.pinned_model}"
        )
    return decided
