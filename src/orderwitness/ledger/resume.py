"""Resuming a run after its worker died: reconcile, never repeat.

The resumed worker takes a new fence, so whatever its predecessor still holds is
stale. Then every attempt left in flight is settled from the ledger alone:

- ``reserved``: never dispatched, so nothing ran. The reservation is returned.
- ``dispatched`` with a receipt the caller can find: committed at its actual cost.
- ``dispatched`` without one: it may have run, or been billed. Charged in full.

A lost execution is never retried in the guest it may have changed. A retry is a
new attempt, with a new dispatch key, paid from what remains. Spending, the
fence and the deadline only ever move forward, so a restart buys nothing.
"""

from __future__ import annotations

from collections.abc import Callable

from orderwitness.ledger.budget import Charge
from orderwitness.ledger.errors import AttemptError, BindingMismatchError, RunClosedError
from orderwitness.ledger.records import Attempt, AttemptState, Lease, RunPhase
from orderwitness.ledger.store import Ledger
from orderwitness.models.base import StrictModel


class Binding(StrictModel):
    """What the resuming worker was given to work on; it must be what the run was admitted with."""

    source_sha: str
    image: str
    policy_hash: str


class FoundReceipt(StrictModel):
    """A receipt the dead worker stored before the ledger heard about it."""

    digest: str
    actual: Charge


ReceiptLookup = Callable[[Attempt], FoundReceipt | None]


def any_receipt(*lookups: ReceiptLookup) -> ReceiptLookup:
    """One lookup over several stores, such as replays' receipts and the model's replies."""

    def find(attempt: Attempt) -> FoundReceipt | None:
        return next((found for look in lookups if (found := look(attempt)) is not None), None)

    return find


class ResumeReport(StrictModel):
    run_id: str
    lease: Lease
    released: tuple[str, ...]
    """Never dispatched; their reservations were returned."""
    committed: tuple[str, ...]
    """Dispatched, and their receipts were found."""
    lost: tuple[str, ...]
    """Dispatched without an admissible receipt; charged their worst case."""
    refused_receipts: tuple[str, ...]
    """Lost although a receipt was found, because the ledger refused it."""
    remaining: Charge
    deadline_passed: bool


def resume(
    ledger: Ledger,
    run_id: str,
    *,
    worker: str,
    binding: Binding,
    find_receipt: ReceiptLookup,
    ttl_ms: int,
) -> ResumeReport:
    """Take the run over and settle everything its previous worker left open.

    A binding that differs from the run's is refused before anything changes: the
    work would no longer be about the admitted source, image or policy.
    """
    run = ledger.run(run_id)
    if run.phase is RunPhase.CLOSED:
        raise RunClosedError(f"run {run_id} is closed")
    differing = [
        name
        for name in ("source_sha", "image", "policy_hash")
        if getattr(run, name) != getattr(binding, name)
    ]
    if differing:
        raise BindingMismatchError(f"run {run_id} was admitted with another {', '.join(differing)}")
    lease = ledger.claim(run_id, worker, ttl_ms=ttl_ms)
    released = [
        ledger.release(lease, attempt.key).key
        for attempt in ledger.attempts(run_id, frozenset({AttemptState.RESERVED}))
    ]
    committed: list[str] = []
    lost: list[str] = []
    refused: list[str] = []
    for attempt in ledger.attempts(run_id, frozenset({AttemptState.DISPATCHED})):
        found = find_receipt(attempt)
        if found is not None:
            try:
                ledger.commit(lease, attempt.key, actual=found.actual, receipt_digest=found.digest)
            except AttemptError:
                refused.append(attempt.key)
            else:
                committed.append(attempt.key)
                continue
        ledger.lose(lease, attempt.key)
        lost.append(attempt.key)
    state = ledger.run(run_id)
    return ResumeReport(
        run_id=run_id,
        lease=lease,
        released=tuple(released),
        committed=tuple(committed),
        lost=tuple(lost),
        refused_receipts=tuple(refused),
        remaining=state.remaining,
        deadline_passed=ledger.now() >= state.deadline_ms,
    )
