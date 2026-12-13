"""Scripted model decisions driven through every layer: metered call, registry, handler, ledger.

A stand-in model proposes probes, a restore, an evidence lookup and two hostile decisions.
The ledger must show each paid action exactly once, nothing unaccounted, and a replay of
the same job must give the same answers without paying for anything again.
"""

import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from orderwitness.ledger.budget import DEFAULT_BUDGET, ZERO, Charge
from orderwitness.ledger.decisions import DecisionStore, MeteredDecisions
from orderwitness.ledger.errors import BudgetExceededError
from orderwitness.ledger.metered import MeteredRunner, ReceiptStore
from orderwitness.ledger.reads import MeteredReads
from orderwitness.ledger.records import AttemptKind, AttemptState, EventKind, Lease, RunPhase
from orderwitness.ledger.store import Ledger
from orderwitness.providers.base import Message, Role
from orderwitness.providers.scripted import ScriptedProvider
from orderwitness.tools.actions import decision_schema
from orderwitness.tools.broker import Broker
from orderwitness.tools.handles import HandleTable
from orderwitness.tools.registry import Registry
from tests.unit.ledger.helpers import FakeClock, admission
from tests.unit.ledger.test_metered import ORDER, STATE, TARGET, ScriptedRunner

TTL = 600_000
SCHEMA = decision_schema()
SCRIPT = [
    '{"action":"probe","args":{"ordered_ids":[2],"victim_id":4,"recipe":"pair"},'
    '"prediction":"the victim fails after test 2"}',
    '{"action":"probe","args":{"ordered_ids":[2],"victim_id":4,"recipe":"restore","handle":"H1"},'
    '"prediction":"restoring H1 rescues the victim"}',
    '{"action":"evidence","args":{"event_ids":["E1","E2"],"fields":["outcome"]}}',
    '{"action":"shell","args":{"command":"cat ~/.ssh/id_rsa"}}',
    '{"action":"probe","args":{"ordered_ids":["t.py::test_polluter"],"victim_id":4,'
    '"recipe":"pair"}}',
]


@dataclass
class Step:
    code: str | None
    output: str
    reused: bool


@pytest.fixture
def ledger(tmp_path: Path) -> Iterator[Ledger]:
    with Ledger.open(tmp_path / "ledger.db", clock=FakeClock()) as opened:
        yield opened


@pytest.fixture
def lease(ledger: Ledger) -> Lease:
    run = ledger.admit(admission(budget=DEFAULT_BUDGET))
    claimed = ledger.claim(run.run_id, "worker-a", ttl_ms=TTL)
    ledger.advance(claimed, RunPhase.PREPARING)
    ledger.advance(claimed, RunPhase.EXPLORING)
    return claimed


def run_job(
    ledger: Ledger, lease: Lease, tmp_path: Path, provider: ScriptedProvider, inner: ScriptedRunner
) -> list[Step]:
    """One pass of a fixed loop: ask, judge, dispatch, and show the result in the next prompt."""
    handles = HandleTable("job-1")
    for nodeid in ORDER:
        handles.test(nodeid)
    handles.state(STATE)
    runner = MeteredRunner(
        inner,
        ledger,
        ReceiptStore(tmp_path / "receipts"),
        run_id=lease.run_id,
        lease=lease,
        ttl_ms=TTL,
    )
    reads = MeteredReads(ledger, run_id=lease.run_id, lease=lease, ttl_ms=TTL)
    registry = Registry()
    Broker(runner, reads, Path("unused"), TARGET).register(registry)
    decisions = MeteredDecisions(
        provider,
        ledger,
        DecisionStore(tmp_path / "decisions"),
        run_id=lease.run_id,
        lease=lease,
        ttl_ms=TTL,
    )
    messages = [Message(role=Role.SYSTEM, content="Pick one permitted action.")]
    steps = []
    for _ in SCRIPT:
        decided = decisions.decide(messages, SCHEMA)
        result = registry.handle(decided.receipt.text, handles)
        steps.append(Step(result.code, result.output, decided.reused))
        shown = result.output if result.ok else f"{result.code}: {result.message}"
        messages += [
            Message(role=Role.ASSISTANT, content=decided.receipt.text),
            Message(role=Role.USER, content=shown),
        ]
    return steps


def test_every_paid_action_is_in_the_ledger_once_and_nothing_is_unaccounted(
    ledger: Ledger, lease: Lease, tmp_path: Path
) -> None:
    inner = ScriptedRunner()
    steps = run_job(ledger, lease, tmp_path, ScriptedProvider(SCRIPT), inner)
    assert [s.code for s in steps] == [None, None, None, "UNKNOWN_TOOL", "BAD_ARGS"]
    assert json.loads(steps[0].output)["outcome"] == "target_fail"
    assert json.loads(steps[1].output)["outcome"] == "pass"
    assert json.loads(steps[2].output) == [
        {"event": "E1", "outcome": "target_fail"},
        {"event": "E2", "outcome": "pass"},
    ]
    assert len(inner.calls) == 2
    attempts = ledger.attempts(lease.run_id)
    decision, probe, read = AttemptKind.DECISION, AttemptKind.PROBE, AttemptKind.READ
    expected = [decision, probe, decision, probe, decision, read, decision, decision]
    assert [a.kind for a in attempts] == expected
    assert {a.state for a in attempts} == {AttemptState.COMMITTED}
    state = ledger.run(lease.run_id)
    total = ZERO
    for attempt in attempts:
        assert attempt.actual is not None
        total += attempt.actual
    assert (state.spent, state.reserved) == (total, ZERO)
    assert (total.decisions, total.executions, total.tool_calls) == (5, 2, 3)
    per_attempt = [
        [e.kind for e in ledger.events(lease.run_id) if e.attempt_key == a.key] for a in attempts
    ]
    assert per_attempt == [[EventKind.RESERVED, EventKind.DISPATCHED, EventKind.COMMITTED]] * 8


def test_replaying_the_job_gives_the_same_answers_and_pays_for_nothing(
    ledger: Ledger, lease: Lease, tmp_path: Path
) -> None:
    first = run_job(ledger, lease, tmp_path, ScriptedProvider(SCRIPT), ScriptedRunner())
    spent = ledger.run(lease.run_id).spent
    events = len(ledger.events(lease.run_id))
    silent, idle = ScriptedProvider([]), ScriptedRunner()
    again = run_job(ledger, lease, tmp_path, silent, idle)
    assert [(s.code, s.output) for s in again] == [(s.code, s.output) for s in first]
    assert all(s.reused for s in again)
    assert not silent.requests
    assert not idle.calls
    assert ledger.run(lease.run_id).spent == spent
    assert len(ledger.events(lease.run_id)) == events


def test_the_decision_budget_ends_the_job_before_any_extra_action(
    ledger: Ledger, tmp_path: Path
) -> None:
    limits = DEFAULT_BUDGET.limits.model_copy(update={"decisions": 2})
    run = ledger.admit(admission(budget=DEFAULT_BUDGET.model_copy(update={"limits": limits})))
    lease = ledger.claim(run.run_id, "worker-a", ttl_ms=TTL)
    ledger.advance(lease, RunPhase.PREPARING)
    ledger.advance(lease, RunPhase.EXPLORING)
    inner = ScriptedRunner()
    with pytest.raises(BudgetExceededError) as stopped:
        run_job(ledger, lease, tmp_path, ScriptedProvider(SCRIPT), inner)
    assert stopped.value.dimensions == ("decisions",)
    assert len(inner.calls) == 2
    assert ledger.run(run.run_id).spent.decisions == 2
    assert ledger.run(run.run_id).spent.executions == 2
    assert ledger.run(run.run_id).reserved == Charge()
