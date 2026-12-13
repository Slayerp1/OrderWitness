"""Read-only tool calls: each is one tool call reserved before it is answered, never paid twice."""

import pytest

from orderwitness.ledger.budget import Charge
from orderwitness.ledger.durable import ReceiptStoreError
from orderwitness.ledger.errors import BudgetExceededError
from orderwitness.ledger.reads import MeteredReads, answer_digest, read_key
from orderwitness.ledger.records import AttemptKind, AttemptState, EventKind, Lease
from orderwitness.ledger.store import Ledger
from tests.unit.ledger.test_decisions import TTL, budget, started


def reads(ledger: Ledger, lease: Lease | None, run_id: str) -> MeteredReads:
    return MeteredReads(ledger, run_id=run_id, lease=lease, ttl_ms=TTL)


class Answer:
    """Counts how often it was asked."""

    def __init__(self, text: str = '{"event":"E1"}') -> None:
        self.text = text
        self.asked = 0

    def __call__(self) -> str:
        self.asked += 1
        return self.text


def test_a_read_is_one_tool_call_reserved_before_it_is_answered(ledger: Ledger) -> None:
    lease = started(ledger)
    answered = reads(ledger, lease, lease.run_id).read("evidence", "a" * 64, Answer())
    assert (answered.text, answered.reused) == ('{"event":"E1"}', False)
    attempt = ledger.attempt(answered.key)
    assert (attempt.kind, attempt.state) == (AttemptKind.READ, AttemptState.COMMITTED)
    assert attempt.receipt_digest == answer_digest(answered.key, answered.text)
    assert ledger.run(lease.run_id).spent == Charge.read()
    kinds = [e.kind for e in ledger.events(lease.run_id) if e.attempt_key == answered.key]
    assert kinds == [EventKind.RESERVED, EventKind.DISPATCHED, EventKind.COMMITTED]


def test_the_tool_call_budget_stops_a_read_before_it_is_answered(ledger: Ledger) -> None:
    lease = started(ledger, budget(tool_calls=1))
    metered = reads(ledger, lease, lease.run_id)
    metered.read("evidence", "a" * 64, Answer())
    late = Answer()
    with pytest.raises(BudgetExceededError) as refused:
        metered.read("evidence", "a" * 64, late)
    assert refused.value.dimensions == ("tool_calls",)
    assert late.asked == 0


def test_the_same_read_at_the_same_step_is_answered_again_for_nothing(ledger: Ledger) -> None:
    lease = started(ledger)
    reads(ledger, lease, lease.run_id).read("evidence", "a" * 64, Answer())
    again = reads(ledger, lease, lease.run_id).read("evidence", "a" * 64, Answer())
    assert again.reused
    assert ledger.run(lease.run_id).spent == Charge.read()
    reader = reads(ledger, None, lease.run_id)
    assert reader.read("evidence", "a" * 64, Answer()).reused
    with pytest.raises(ReceiptStoreError, match="never committed"):
        reader.read("evidence", "a" * 64, Answer())


def test_a_read_whose_answer_changed_since_it_was_committed_is_refused(ledger: Ledger) -> None:
    lease = started(ledger)
    reads(ledger, lease, lease.run_id).read("evidence", "a" * 64, Answer())
    with pytest.raises(ReceiptStoreError, match="no longer gives"):
        reads(ledger, lease, lease.run_id).read("evidence", "a" * 64, Answer('{"event":"E2"}'))


def test_a_read_that_fails_is_charged_and_the_next_one_is_a_new_attempt(ledger: Ledger) -> None:
    lease = started(ledger)

    def broken() -> str:
        raise OSError("the receipt directory is gone")

    with pytest.raises(OSError, match="gone"):
        reads(ledger, lease, lease.run_id).read("evidence", "a" * 64, broken)
    answered = reads(ledger, lease, lease.run_id).read("evidence", "a" * 64, Answer())
    assert answered.key == read_key(lease.run_id, 0, "evidence", "a" * 64, 2)
    first, _ = ledger.attempts(lease.run_id)
    assert first.state is AttemptState.LOST
    assert ledger.run(lease.run_id).spent == Charge.read() + Charge.read()


def test_a_lease_for_another_run_is_refused(ledger: Ledger) -> None:
    lease = started(ledger)
    with pytest.raises(ValueError, match="another run"):
        reads(ledger, lease, "r-other")
