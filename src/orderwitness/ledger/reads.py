"""Read-only tool calls paid for through the ledger: one tool call each, reserved first.

A read changes nothing outside the controller, and its answer is a pure function of what
the ledger already holds, so no receipt file is kept. The attempt is committed with the
digest of its key and answer. A read committed earlier at the same step is answered again
without a new charge, and its answer must still have the digest that was committed.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from orderwitness.ledger.budget import Charge
from orderwitness.ledger.durable import ReceiptStoreError
from orderwitness.ledger.errors import AttemptError, LedgerError
from orderwitness.ledger.records import (
    OPEN_ATTEMPT_STATES,
    AttemptKind,
    AttemptState,
    Lease,
    canonical_json,
    digest,
)
from orderwitness.ledger.store import Ledger


def read_key(run_id: str, index: int, tool: str, request: str, attempt: int = 1) -> str:
    """The dispatch key of a run's ``index``-th read, and of its retries after a loss."""
    base = f"{run_id}/read/{index}/{tool}/{request[:16]}"
    return base if attempt == 1 else f"{base}#{attempt}"


def answer_digest(key: str, answer: str) -> str:
    return digest(canonical_json({"key": key, "answer": answer}))


@dataclass(frozen=True)
class Answered:
    key: str
    text: str
    reused: bool


class MeteredReads:
    """Every read-only tool call reserved, dispatched and committed as one tool call."""

    def __init__(self, ledger: Ledger, *, run_id: str, lease: Lease | None, ttl_ms: int) -> None:
        if lease is not None and lease.run_id != run_id:
            raise ValueError("the lease is for another run")
        self.ledger = ledger
        self.run_id = run_id
        self.lease = lease
        self.ttl_ms = ttl_ms
        self._index = 0

    def read(self, tool: str, request: str, answer: Callable[[], str]) -> Answered:
        """Pay for one read of ``tool`` asked as ``request`` (a digest), then answer it."""
        index = self._index
        self._index += 1
        attempt = 1
        while True:
            key = read_key(self.run_id, index, tool, request, attempt)
            try:
                existing = self.ledger.attempt(key)
            except AttemptError:
                break
            if existing.state is AttemptState.COMMITTED:
                text = answer()
                if answer_digest(key, text) != existing.receipt_digest:
                    raise ReceiptStoreError(f"read {key} no longer gives the answer committed")
                return Answered(key=key, text=text, reused=True)
            if existing.state in OPEN_ATTEMPT_STATES:
                raise LedgerError(f"attempt {key} is still {existing.state}; resume the run first")
            attempt += 1
        if self.lease is None:
            raise ReceiptStoreError(f"read {index} was never committed, and nothing may be spent")
        lease = self.lease = self.ledger.renew(self.lease, ttl_ms=self.ttl_ms)
        self.ledger.reserve(
            lease, key=key, kind=AttemptKind.READ, action_digest=request, worst=Charge.read()
        )
        self.ledger.dispatch(lease, key)
        try:
            text = answer()
        except BaseException:
            self.ledger.lose(lease, key)
            raise
        self.ledger.commit(
            lease, key, actual=Charge.read(), receipt_digest=answer_digest(key, text)
        )
        return Answered(key=key, text=text, reused=False)
