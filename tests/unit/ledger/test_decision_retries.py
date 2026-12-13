"""Transient provider errors: retried twice inside one reservation, then recorded as an outage."""

from pathlib import Path

import pytest

from orderwitness.ledger.budget import Charge
from orderwitness.ledger.decisions import (
    BACKOFF_MS,
    MAX_RETRIES,
    DecisionOutcome,
    DecisionStore,
    MeteredDecisions,
)
from orderwitness.ledger.records import AttemptState, EventKind, Lease
from orderwitness.ledger.store import Ledger
from orderwitness.providers.base import TransientProviderError
from orderwitness.providers.scripted import Fail, ScriptedProvider, Step
from tests.unit.ledger.helpers import FakeClock
from tests.unit.ledger.test_decisions import MESSAGES, SCHEMA, STOP, TTL, started


def busy(retry_after_ms: int | None = None) -> Fail:
    return Fail(TransientProviderError("overloaded", retry_after_ms=retry_after_ms))


class Waits:
    """Advances the fake clock instead of sleeping, and remembers every wait and jitter cap."""

    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.slept: list[int] = []
        self.caps: list[int] = []

    def sleep(self, ms: int) -> None:
        self.slept.append(ms)
        self.clock.advance(ms)

    def jitter(self, cap: int) -> int:
        self.caps.append(cap)
        return cap


@pytest.fixture
def store(tmp_path: Path) -> DecisionStore:
    return DecisionStore(tmp_path / "decisions")


@pytest.fixture
def waits(clock: FakeClock) -> Waits:
    return Waits(clock)


def deciding(
    script: list[Step], ledger: Ledger, store: DecisionStore, waits: Waits, lease: Lease
) -> tuple[ScriptedProvider, MeteredDecisions]:
    provider = ScriptedProvider(script)
    runner = MeteredDecisions(
        provider,
        ledger,
        store,
        run_id=lease.run_id,
        lease=lease,
        ttl_ms=TTL,
        sleep=waits.sleep,
        jitter=waits.jitter,
    )
    return provider, runner


def test_a_transient_error_is_retried_inside_the_same_reservation(
    ledger: Ledger, store: DecisionStore, waits: Waits
) -> None:
    lease = started(ledger)
    provider, runner = deciding([busy(), STOP], ledger, store, waits, lease)
    decided = runner.decide(MESSAGES, SCHEMA)
    assert decided.receipt.outcome is DecisionOutcome.REPLIED
    assert (decided.receipt.retries, decided.receipt.waited_ms) == (1, BACKOFF_MS)
    assert len(provider.requests) == 2
    (attempt,) = ledger.attempts(lease.run_id)
    assert attempt.state is AttemptState.COMMITTED
    kinds = [e.kind for e in ledger.events(lease.run_id) if e.attempt_key == attempt.key]
    assert kinds == [EventKind.RESERVED, EventKind.DISPATCHED, EventKind.COMMITTED]
    assert ledger.run(lease.run_id).spent == decided.receipt.actual


def test_the_wait_is_the_larger_of_retry_after_and_a_doubling_jittered_backoff(
    ledger: Ledger, store: DecisionStore, waits: Waits
) -> None:
    lease = started(ledger)
    _, runner = deciding([busy(), busy(3_000), STOP], ledger, store, waits, lease)
    runner.decide(MESSAGES, SCHEMA)
    assert waits.caps == [BACKOFF_MS, 2 * BACKOFF_MS]
    assert waits.slept == [BACKOFF_MS, 3_000]


def test_when_the_retries_run_out_the_decision_commits_as_an_outage(
    ledger: Ledger, store: DecisionStore, waits: Waits
) -> None:
    lease = started(ledger)
    provider, runner = deciding([busy(), busy(), busy(), STOP], ledger, store, waits, lease)
    decided = runner.decide(MESSAGES, SCHEMA)
    assert len(provider.requests) == 1 + MAX_RETRIES
    receipt = decided.receipt
    assert (receipt.outcome, receipt.text, receipt.retries) == (DecisionOutcome.OUTAGE, "", 2)
    (attempt,) = ledger.attempts(lease.run_id)
    assert attempt.state is AttemptState.COMMITTED
    assert attempt.actual == Charge(decisions=1)
    assert ledger.run(lease.run_id).spent == Charge(decisions=1)
    assert store.get(attempt.key) == (attempt.receipt_digest, receipt)


def test_no_wait_may_end_past_the_search_deadline(
    ledger: Ledger, store: DecisionStore, waits: Waits, clock: FakeClock
) -> None:
    lease = started(ledger)
    clock.now = ledger.run(lease.run_id).search_deadline_ms - 2_000
    lease = ledger.claim(lease.run_id, "worker-a", ttl_ms=TTL)
    provider, runner = deciding([busy(5_000), STOP], ledger, store, waits, lease)
    assert runner.decide(MESSAGES, SCHEMA).receipt.outcome is DecisionOutcome.OUTAGE
    assert len(provider.requests) == 1
    assert not waits.slept


def test_the_lease_outlasts_a_long_retry_after(
    ledger: Ledger, store: DecisionStore, waits: Waits
) -> None:
    lease = started(ledger)
    _, runner = deciding([busy(TTL + 60_000), STOP], ledger, store, waits, lease)
    assert runner.decide(MESSAGES, SCHEMA).receipt.outcome is DecisionOutcome.REPLIED


def test_any_other_failure_after_a_retry_is_still_charged_in_full(
    ledger: Ledger, store: DecisionStore, waits: Waits
) -> None:
    lease = started(ledger)
    script: list[Step] = [busy(), Fail(ConnectionResetError("reset after sending"))]
    _, runner = deciding(script, ledger, store, waits, lease)
    with pytest.raises(ConnectionResetError):
        runner.decide(MESSAGES, SCHEMA)
    (attempt,) = ledger.attempts(lease.run_id)
    assert attempt.state is AttemptState.LOST
    assert ledger.run(lease.run_id).spent == attempt.worst


def test_a_lease_shorter_than_one_call_is_refused(ledger: Ledger, store: DecisionStore) -> None:
    lease = started(ledger)
    with pytest.raises(ValueError, match="outlast one call"):
        MeteredDecisions(
            ScriptedProvider([]),
            ledger,
            store,
            run_id=lease.run_id,
            lease=lease,
            ttl_ms=1_000,
            timeout_ms=1_000,
        )
