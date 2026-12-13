"""Search paid for through the ledger: every probe reserved, stored and committed, none twice."""

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from orderwitness.ledger.budget import DEFAULT_BUDGET, ZERO, Charge
from orderwitness.ledger.durable import ReceiptStoreError
from orderwitness.ledger.errors import LedgerError
from orderwitness.ledger.metered import MeteredRunner, ReceiptStore, probe_key
from orderwitness.ledger.records import AttemptKind, AttemptState, Lease, RunPhase
from orderwitness.ledger.resume import Binding, resume
from orderwitness.ledger.store import Ledger
from orderwitness.models import FailureSignature, Phase
from orderwitness.probe.search import SearchReport, SearchStatus, search_polluter
from orderwitness.sandbox import RunReceipt
from tests.unit.ledger.helpers import admission
from tests.unit.probe.test_classify import clean, phase, receipt, sig

TTL = 600_000
ORDER = ["t.py::test_a", "t.py::test_b", "t.py::test_polluter", "t.py::test_c", "t.py::test_victim"]
VICTIM = ORDER[-1]
TARGET = FailureSignature(
    phase=Phase.CALL, exception_type="builtins.AssertionError", location="t.py:9"
)
BINDING = Binding(source_sha="886d7de", image="sha256:aaaa", policy_hash="policy-1")


class WorkerStoppedError(Exception):
    """Stands in for the worker being stopped halfway through a probe."""


class ScriptedRunner:
    """A world in which the victim fails exactly when test_polluter ran before it."""

    def __init__(self, interrupt_at: int | None = None) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.interrupt_at = interrupt_at

    def run(self, project: Path, order: Sequence[str]) -> RunReceipt:
        if len(self.calls) == self.interrupt_at:
            raise WorkerStoppedError
        requested = tuple(order)
        self.calls.append(requested)
        phases: list[dict[str, Any]] = []
        for nodeid in requested[:-1]:
            phases += clean(nodeid)
        if "t.py::test_polluter" in requested:
            phases += [
                phase(VICTIM, "setup", "passed"),
                phase(VICTIM, "call", "failed", sig()),
                phase(VICTIM, "teardown", "passed"),
            ]
        else:
            phases += clean(VICTIM)
        return receipt(requested, phases)


def started(ledger: Ledger) -> Lease:
    run = ledger.admit(admission(budget=DEFAULT_BUDGET))
    lease = ledger.claim(run.run_id, "worker-a", ttl_ms=TTL)
    ledger.advance(lease, RunPhase.PREPARING)
    ledger.advance(lease, RunPhase.EXPLORING)
    return lease


def metered(
    inner: ScriptedRunner, ledger: Ledger, store: ReceiptStore, lease: Lease | None, run_id: str
) -> MeteredRunner:
    return MeteredRunner(inner, ledger, store, run_id=run_id, lease=lease, ttl_ms=TTL)


def search(runner: MeteredRunner) -> SearchReport:
    return search_polluter(runner, Path("unused"), ORDER, TARGET)


def resumed(ledger: Ledger, run_id: str, store: ReceiptStore) -> Lease:
    return resume(
        ledger, run_id, worker="worker-a", binding=BINDING, find_receipt=store.find, ttl_ms=TTL
    ).lease


def test_every_probe_is_paid_for_stored_and_committed(ledger: Ledger, tmp_path: Path) -> None:
    lease = started(ledger)
    store = ReceiptStore(tmp_path / "receipts")
    runner = metered(ScriptedRunner(), ledger, store, lease, lease.run_id)
    report = search(runner)
    assert report.status is SearchStatus.POLLUTER_FOUND
    assert report.polluter == "t.py::test_polluter"
    probes = len(report.probes)
    state = ledger.run(lease.run_id)
    assert state.spent == Charge(executions=probes, tool_calls=probes)
    assert state.reserved == ZERO
    attempts = ledger.attempts(lease.run_id)
    assert [a.state for a in attempts] == [AttemptState.COMMITTED] * probes
    for index, (attempt, probe) in enumerate(zip(attempts, report.probes, strict=True)):
        assert attempt.key == probe_key(lease.run_id, index, probe.order)
        stored = store.get(attempt.key)
        assert stored is not None
        assert stored[0] == attempt.receipt_digest
    assert runner.reused == []


def test_searching_again_reuses_every_receipt_and_spends_nothing(
    ledger: Ledger, tmp_path: Path
) -> None:
    lease = started(ledger)
    store = ReceiptStore(tmp_path / "receipts")
    first = search(metered(ScriptedRunner(), ledger, store, lease, lease.run_id))
    spent = ledger.run(lease.run_id).spent
    inner = ScriptedRunner()
    again = metered(inner, ledger, store, resumed(ledger, lease.run_id, store), lease.run_id)
    second = search(again)
    assert inner.calls == []
    assert again.reused == list(range(len(first.probes)))
    assert ledger.run(lease.run_id).spent == spent
    assert (second.status, second.minimal) == (first.status, first.minimal)
    assert [p.order for p in second.probes] == [p.order for p in first.probes]


def test_an_interrupted_probe_is_charged_and_the_rerun_pays_only_for_the_rest(
    ledger: Ledger, tmp_path: Path
) -> None:
    lease = started(ledger)
    store = ReceiptStore(tmp_path / "receipts")
    with pytest.raises(WorkerStoppedError):
        search(metered(ScriptedRunner(interrupt_at=3), ledger, store, lease, lease.run_id))
    assert [a.state for a in ledger.attempts(lease.run_id)][-1] is AttemptState.LOST
    inner = ScriptedRunner()
    runner = metered(inner, ledger, store, resumed(ledger, lease.run_id, store), lease.run_id)
    report = search(runner)
    assert report.polluter == "t.py::test_polluter"
    assert runner.reused == [0, 1, 2]
    assert len(inner.calls) == len(report.probes) - 3
    assert ledger.run(lease.run_id).spent.executions == len(report.probes) + 1
    retried = probe_key(lease.run_id, 3, report.probes[3].order, attempt=2)
    assert ledger.attempt(retried).state is AttemptState.COMMITTED


def test_a_receipt_written_before_a_crash_is_committed_on_resume(
    ledger: Ledger, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lease = started(ledger)
    store = ReceiptStore(tmp_path / "receipts")
    real_commit = Ledger.commit

    def die_before_commit(self: Ledger, *args: Any, **kwargs: Any) -> Any:
        raise WorkerStoppedError

    monkeypatch.setattr(Ledger, "commit", die_before_commit)
    with pytest.raises(WorkerStoppedError):
        search(metered(ScriptedRunner(), ledger, store, lease, lease.run_id))
    monkeypatch.setattr(Ledger, "commit", real_commit)
    (dispatched,) = ledger.attempts(lease.run_id, frozenset({AttemptState.DISPATCHED}))
    report = resume(
        ledger,
        lease.run_id,
        worker="worker-a",
        binding=BINDING,
        find_receipt=store.find,
        ttl_ms=TTL,
    )
    assert report.committed == (dispatched.key,)
    assert ledger.run(lease.run_id).spent == Charge.probe()


def test_a_closed_run_rebuilds_its_report_from_receipts_alone(
    ledger: Ledger, tmp_path: Path
) -> None:
    lease = started(ledger)
    store = ReceiptStore(tmp_path / "receipts")
    first = search(metered(ScriptedRunner(), ledger, store, lease, lease.run_id))
    inner = ScriptedRunner()
    rebuilt = search(metered(inner, ledger, store, None, lease.run_id))
    assert inner.calls == []
    assert rebuilt.minimal == first.minimal


def test_without_a_lease_a_missing_probe_is_refused(ledger: Ledger, tmp_path: Path) -> None:
    lease = started(ledger)
    store = ReceiptStore(tmp_path / "receipts")
    with pytest.raises(ReceiptStoreError, match="never committed"):
        search(metered(ScriptedRunner(), ledger, store, None, lease.run_id))


def test_a_stored_receipt_that_changed_is_refused(ledger: Ledger, tmp_path: Path) -> None:
    lease = started(ledger)
    store = ReceiptStore(tmp_path / "receipts")
    search(metered(ScriptedRunner(), ledger, store, lease, lease.run_id))
    first = ledger.attempts(lease.run_id)[0]
    stored = store.path(first.key)
    stored.write_text(stored.read_text().replace('"wall_ms":10', '"wall_ms":11'))
    with pytest.raises(ReceiptStoreError, match="not the one committed"):
        search(metered(ScriptedRunner(), ledger, store, None, lease.run_id))


def test_an_open_attempt_must_be_reconciled_first(ledger: Ledger, tmp_path: Path) -> None:
    lease = started(ledger)
    store = ReceiptStore(tmp_path / "receipts")
    key = probe_key(lease.run_id, 0, ORDER)
    ledger.reserve(
        lease,
        key=key,
        kind=AttemptKind.PROBE,
        action_digest="x",
        worst=Charge.probe(),
    )
    with pytest.raises(LedgerError, match="resume the run first"):
        search(metered(ScriptedRunner(), ledger, store, lease, lease.run_id))


def test_a_lease_for_another_run_is_refused(ledger: Ledger, tmp_path: Path) -> None:
    lease = started(ledger)
    with pytest.raises(ValueError, match="another run"):
        metered(ScriptedRunner(), ledger, ReceiptStore(tmp_path), lease, "r-other")
