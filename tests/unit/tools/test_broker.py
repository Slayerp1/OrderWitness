"""The probe handler: issued handles in, a paid replay, an observation out."""

import json
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from orderwitness.ledger.budget import DEFAULT_BUDGET, Charge
from orderwitness.ledger.durable import ReceiptStoreError
from orderwitness.ledger.metered import MeteredRunner, ReceiptStore
from orderwitness.ledger.reads import MeteredReads
from orderwitness.ledger.records import AttemptKind, AttemptState, Lease, RunPhase
from orderwitness.ledger.store import Ledger
from orderwitness.sandbox import ContainerRunnerError, Intervention, RunReceipt
from orderwitness.tools.broker import Broker
from orderwitness.tools.handles import HandleTable
from orderwitness.tools.registry import Registry, ToolResult
from tests.unit.ledger.helpers import FakeClock, admission
from tests.unit.ledger.test_metered import ORDER, STATE, TARGET, VICTIM, ScriptedRunner
from tests.unit.probe.test_classify import receipt

TTL = 600_000
POLLUTER = "t.py::test_polluter"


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


def table() -> HandleTable:
    handles = HandleTable("job-1")
    for nodeid in ORDER:
        handles.test(nodeid)
    handles.state(STATE)
    return handles


class Job:
    """One job's broker, registry and handles over a scripted world."""

    def __init__(
        self, ledger: Ledger, lease: Lease, tmp_path: Path, inner: ScriptedRunner | None = None
    ) -> None:
        self.ledger = ledger
        self.inner = inner or ScriptedRunner()
        self.runner = MeteredRunner(
            self.inner,
            ledger,
            ReceiptStore(tmp_path / "receipts"),
            run_id=lease.run_id,
            lease=lease,
            ttl_ms=TTL,
        )
        self.reads = MeteredReads(ledger, run_id=lease.run_id, lease=lease, ttl_ms=TTL)
        self.registry = Registry()
        self.broker = Broker(self.runner, self.reads, Path("unused"), TARGET)
        self.broker.register(self.registry)
        self.handles = table()

    def probe(self, ordered: list[int], recipe: str, handle: str | None = None) -> ToolResult:
        args: dict[str, Any] = {"victim_id": 4, "recipe": recipe}
        if ordered:
            args["ordered_ids"] = ordered
        if handle is not None:
            args["handle"] = handle
        return self.registry.handle(json.dumps({"action": "probe", "args": args}), self.handles)

    def evidence(self, events: list[str], fields: list[str]) -> ToolResult:
        decision = {"action": "evidence", "args": {"event_ids": events, "fields": fields}}
        return self.registry.handle(json.dumps(decision), self.handles)


def test_a_pair_probe_replays_the_named_tests_and_returns_an_observation(
    ledger: Ledger, lease: Lease, tmp_path: Path
) -> None:
    job = Job(ledger, lease, tmp_path)
    result = job.probe([2], "pair")
    assert result.ok, result.message
    shown = json.loads(result.output)
    assert shown["outcome"] == "target_fail"
    assert (shown["actual_order"], shown["event"]) == ([2, 4], "E1")
    assert job.inner.calls == [(POLLUTER, VICTIM)]
    assert job.handles.event_of("E1") == job.runner.last_key
    assert ledger.run(lease.run_id).spent == Charge.probe()


def test_alone_replays_only_the_victim(ledger: Ledger, lease: Lease, tmp_path: Path) -> None:
    job = Job(ledger, lease, tmp_path)
    assert json.loads(job.probe([], "alone").output)["outcome"] == "pass"
    assert job.inner.calls == [(VICTIM,)]


def test_a_restore_probe_restores_the_issued_handle_at_the_victim(
    ledger: Ledger, lease: Lease, tmp_path: Path
) -> None:
    job = Job(ledger, lease, tmp_path)
    shown = json.loads(job.probe([0, 2], "restore", "H1").output)
    assert (shown["outcome"], shown["restored"], shown["restore_changed"]) == ("pass", "H1", True)
    assert job.inner.interventions == [Intervention("restore", STATE, VICTIM)]


def test_the_model_text_never_reaches_the_runner(
    ledger: Ledger, lease: Lease, tmp_path: Path
) -> None:
    job = Job(ledger, lease, tmp_path)
    decision = {
        "action": "probe",
        "args": {"ordered_ids": [2], "victim_id": 4, "recipe": "pair"},
        "prediction": "rm -rf / ; export OW_STATE=1",
        "short_reason": "t.py::test_c should run instead",
    }
    assert job.registry.handle(json.dumps(decision), job.handles).ok
    assert job.inner.calls == [(POLLUTER, VICTIM)]
    assert job.inner.interventions == [None]


def test_a_probe_asked_again_in_a_resumed_job_is_answered_from_its_receipt(
    ledger: Ledger, lease: Lease, tmp_path: Path
) -> None:
    first = Job(ledger, lease, tmp_path).probe([2], "pair").output
    spent = ledger.run(lease.run_id).spent
    again = Job(ledger, lease, tmp_path)
    assert again.probe([2], "pair").output == first
    assert again.runner.reused == [0]
    assert not again.inner.calls
    assert ledger.run(lease.run_id).spent == spent


class Answering(ScriptedRunner):
    """Answers every replay with one prepared receipt."""

    def __init__(self, made: RunReceipt) -> None:
        super().__init__()
        self.made = made

    def run(
        self, project: Path, order: Sequence[str], intervention: Intervention | None = None
    ) -> RunReceipt:
        self.calls.append(tuple(order))
        return self.made


class Refusing(ScriptedRunner):
    def run(
        self, project: Path, order: Sequence[str], intervention: Intervention | None = None
    ) -> RunReceipt:
        raise ContainerRunnerError("the engine did not answer")


DRIFTED = {
    "event": "collection",
    "collected": 1,
    "requested": [POLLUTER, VICTIM],
    "selected": [VICTIM],
    "missing": [POLLUTER],
    "duplicates": [],
}


@pytest.mark.parametrize(
    ("made", "code"),
    [
        (receipt((POLLUTER, VICTIM), [], finished=False, timed_out=True), "TIMEOUT"),
        (receipt((POLLUTER, VICTIM), [], collection=DRIFTED), "DRIFT"),
        (receipt((POLLUTER, VICTIM), [], finished=False), "SETUP"),
    ],
    ids=["timeout", "drift", "unfinished"],
)
def test_a_replay_that_cannot_count_is_a_typed_failure_naming_its_receipt(
    ledger: Ledger, lease: Lease, tmp_path: Path, made: RunReceipt, code: str
) -> None:
    job = Job(ledger, lease, tmp_path, Answering(made))
    result = job.probe([2], "pair")
    assert (result.dispatched, result.code) == (True, code)
    assert "receipt E1" in result.message
    (attempt,) = ledger.attempts(lease.run_id)
    assert attempt.state is AttemptState.COMMITTED


def test_the_broker_keeps_what_each_receipt_showed(
    ledger: Ledger, lease: Lease, tmp_path: Path
) -> None:
    job = Job(ledger, lease, tmp_path)
    job.probe([2], "pair")
    job.probe([2], "restore", "H1")
    assert sorted(job.broker.observed) == ["E1", "E2"]
    assert job.broker.observed["E1"].outcome == "target_fail"
    rescued = job.broker.observed["E2"]
    assert (rescued.outcome, rescued.actual_order) == ("pass", (2, 4))
    assert (rescued.restored, rescued.restore_changed) == ("H1", True)


def test_the_broker_keeps_the_observation_of_a_probe_that_failed(
    ledger: Ledger, lease: Lease, tmp_path: Path
) -> None:
    job = Job(ledger, lease, tmp_path, Answering(ScriptedRunner().run(Path(), ORDER[2:5:2])))
    assert job.probe([2], "restore", "H1").code == "UNSUPPORTED"
    assert job.broker.observed["E1"].restore_changed is None


def test_a_restore_the_guest_did_not_apply_is_unsupported(
    ledger: Ledger, lease: Lease, tmp_path: Path
) -> None:
    job = Job(ledger, lease, tmp_path, Answering(ScriptedRunner().run(Path(), ORDER[2:5:2])))
    result = job.probe([2], "restore", "H1")
    assert result.code == "UNSUPPORTED"
    assert "H1" in result.message


def test_a_guest_that_never_started_is_a_setup_failure_charged_in_full(
    ledger: Ledger, lease: Lease, tmp_path: Path
) -> None:
    job = Job(ledger, lease, tmp_path, Refusing())
    result = job.probe([2], "pair")
    assert result.code == "SETUP"
    (attempt,) = ledger.attempts(lease.run_id)
    assert attempt.state is AttemptState.LOST
    assert ledger.run(lease.run_id).spent == Charge.probe()


def test_evidence_shows_the_named_receipts_again_as_one_paid_read(
    ledger: Ledger, lease: Lease, tmp_path: Path
) -> None:
    job = Job(ledger, lease, tmp_path)
    probed = json.loads(job.probe([2], "pair").output)
    json.loads(job.probe([0, 2], "restore", "H1").output)
    result = job.evidence(["E2", "E1"], ["outcome", "changed_handles"])
    assert result.ok, result.message
    assert json.loads(result.output) == [
        {"event": "E2", "outcome": "pass", "restored": "H1", "restore_changed": True},
        {"event": "E1", "outcome": probed["outcome"]},
    ]
    kinds = [a.kind for a in ledger.attempts(lease.run_id)]
    assert kinds == [AttemptKind.PROBE, AttemptKind.PROBE, AttemptKind.READ]
    assert ledger.run(lease.run_id).spent == Charge.probe() + Charge.probe() + Charge.read()
    assert len(job.inner.calls) == 2


def test_evidence_of_a_receipt_this_job_never_issued_is_refused_unpaid(
    ledger: Ledger, lease: Lease, tmp_path: Path
) -> None:
    job = Job(ledger, lease, tmp_path)
    job.probe([2], "pair")
    result = job.evidence(["E2"], ["outcome"])
    assert (result.dispatched, result.code) == (False, "INVALID_REF")
    assert [a.kind for a in ledger.attempts(lease.run_id)] == [AttemptKind.PROBE]


def test_evidence_never_shows_a_receipt_changed_on_disk(
    ledger: Ledger, lease: Lease, tmp_path: Path
) -> None:
    job = Job(ledger, lease, tmp_path)
    job.probe([2], "pair")
    path = job.runner.receipts.path(job.handles.event_of("E1"))
    path.write_text(path.read_text().replace('"wall_ms":10', '"wall_ms":11'))
    with pytest.raises(ReceiptStoreError, match="not the one committed"):
        job.evidence(["E1"], ["duration"])
    read = ledger.attempts(lease.run_id)[-1]
    assert (read.kind, read.state) == (AttemptKind.READ, AttemptState.LOST)


def test_the_runner_and_the_reads_must_belong_to_one_run(
    ledger: Ledger, lease: Lease, tmp_path: Path
) -> None:
    job = Job(ledger, lease, tmp_path)
    other = MeteredReads(ledger, run_id="r-other", lease=None, ttl_ms=TTL)
    with pytest.raises(ValueError, match="different runs"):
        Broker(job.runner, other, Path("unused"), TARGET)
