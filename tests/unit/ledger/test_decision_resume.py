"""A worker that died around a model call: resumption settles the decision from the ledger alone."""

from pathlib import Path

import pytest

from orderwitness.ledger.budget import Charge
from orderwitness.ledger.decisions import (
    DecisionReceipt,
    DecisionStore,
    MeteredDecisions,
    decision_key,
    request_digest,
)
from orderwitness.ledger.metered import ReceiptStore, probe_key
from orderwitness.ledger.records import AttemptKind, AttemptState, Lease, canonical_json, digest
from orderwitness.ledger.resume import Binding, any_receipt, resume
from orderwitness.ledger.store import Ledger
from orderwitness.providers.scripted import ScriptedProvider
from tests.unit.ledger.test_decisions import MESSAGES, SCHEMA, STOP, TTL, started
from tests.unit.probe.test_classify import clean, receipt

BINDING = Binding(source_sha="886d7de", image="sha256:aaaa", policy_hash="policy-1")
VICTIM = "t.py::test_victim"


class WorkerStoppedError(Exception):
    """Stands in for the worker dying."""


class DiesAfterWriting(DecisionStore):
    """Stores the reply durably, then the worker dies before the ledger hears of it."""

    def put(self, key: str, receipt: DecisionReceipt) -> str:
        super().put(key, receipt)
        raise WorkerStoppedError


def decisions(
    provider: ScriptedProvider, ledger: Ledger, store: DecisionStore, lease: Lease
) -> MeteredDecisions:
    return MeteredDecisions(provider, ledger, store, run_id=lease.run_id, lease=lease, ttl_ms=TTL)


def resumed(ledger: Ledger, run_id: str, store: DecisionStore, probes: ReceiptStore) -> Lease:
    report = resume(
        ledger,
        run_id,
        worker="worker-a",
        binding=BINDING,
        find_receipt=any_receipt(probes.find, store.find),
        ttl_ms=TTL,
    )
    return report.lease


def test_a_reply_stored_before_the_worker_died_is_committed_at_its_cost(
    ledger: Ledger, tmp_path: Path
) -> None:
    lease = started(ledger)
    directory = tmp_path / "decisions"
    dying = decisions(ScriptedProvider([STOP]), ledger, DiesAfterWriting(directory), lease)
    with pytest.raises(WorkerStoppedError):
        dying.decide(MESSAGES, SCHEMA)
    (attempt,) = ledger.attempts(lease.run_id)
    assert attempt.state is AttemptState.DISPATCHED
    store = DecisionStore(directory)
    lease = resumed(ledger, lease.run_id, store, ReceiptStore(tmp_path / "receipts"))
    settled = ledger.attempt(attempt.key)
    assert settled.state is AttemptState.COMMITTED
    stored = store.get(attempt.key)
    assert stored is not None
    assert settled.actual == stored[1].actual != attempt.worst
    assert ledger.run(lease.run_id).spent == stored[1].actual
    silent = ScriptedProvider([])
    again = decisions(silent, ledger, store, lease).decide(MESSAGES, SCHEMA)
    assert again.reused
    assert again.receipt.text == STOP
    assert not silent.requests


def test_a_call_that_left_no_reply_is_charged_in_full_and_asked_again(
    ledger: Ledger, tmp_path: Path
) -> None:
    lease = started(ledger)
    provider = ScriptedProvider([STOP])
    request = request_digest(provider.model_id, MESSAGES, SCHEMA)
    key = decision_key(lease.run_id, 0, request)
    worst = Charge.decision(input_tokens=2_000, max_output_tokens=1_536)
    ledger.reserve(lease, key=key, kind=AttemptKind.DECISION, action_digest=request, worst=worst)
    ledger.dispatch(lease, key)
    store = DecisionStore(tmp_path / "decisions")
    lease = resumed(ledger, lease.run_id, store, ReceiptStore(tmp_path / "receipts"))
    assert ledger.attempt(key).state is AttemptState.LOST
    decided = decisions(provider, ledger, store, lease).decide(MESSAGES, SCHEMA)
    assert decided.key == decision_key(lease.run_id, 0, request, 2)
    assert ledger.run(lease.run_id).spent == worst + decided.receipt.actual


def test_replays_and_replies_left_behind_are_each_settled_from_their_own_store(
    ledger: Ledger, tmp_path: Path
) -> None:
    lease = started(ledger)
    probes = ReceiptStore(tmp_path / "receipts")
    replies = DecisionStore(tmp_path / "decisions")
    order = (VICTIM,)
    probe = probe_key(lease.run_id, 0, order)
    ledger.reserve(
        lease,
        key=probe,
        kind=AttemptKind.PROBE,
        action_digest=digest(canonical_json(list(order))),
        worst=Charge.probe(),
    )
    ledger.dispatch(lease, probe)
    probes.put(probe, receipt(order, clean(VICTIM)))
    with pytest.raises(WorkerStoppedError):
        decisions(
            ScriptedProvider([STOP]), ledger, DiesAfterWriting(tmp_path / "decisions"), lease
        ).decide(MESSAGES, SCHEMA)
    reply = next(a for a in ledger.attempts(lease.run_id) if a.kind is AttemptKind.DECISION)
    lease = resumed(ledger, lease.run_id, replies, probes)
    stored = replies.get(reply.key)
    assert stored is not None
    assert [a.state for a in ledger.attempts(lease.run_id)] == [AttemptState.COMMITTED] * 2
    assert ledger.run(lease.run_id).spent == Charge.probe() + stored[1].actual


def test_each_store_answers_only_for_its_own_kind_of_attempt(
    ledger: Ledger, tmp_path: Path
) -> None:
    lease = started(ledger)
    store = DecisionStore(tmp_path / "decisions")
    key = decisions(ScriptedProvider([STOP]), ledger, store, lease).decide(MESSAGES, SCHEMA).key
    attempt = ledger.attempt(key)
    assert store.find(attempt) is not None
    assert ReceiptStore(tmp_path / "decisions").find(attempt) is None
    as_probe = attempt.model_copy(update={"kind": AttemptKind.PROBE})
    assert store.find(as_probe) is None


def test_a_reply_stored_under_another_key_is_not_accepted(ledger: Ledger, tmp_path: Path) -> None:
    lease = started(ledger)
    directory = tmp_path / "decisions"
    with pytest.raises(WorkerStoppedError):
        decisions(ScriptedProvider([STOP]), ledger, DiesAfterWriting(directory), lease).decide(
            MESSAGES, SCHEMA
        )
    (attempt,) = ledger.attempts(lease.run_id)
    store = DecisionStore(directory)
    stored = store.get(attempt.key)
    assert stored is not None
    store.put(attempt.key, stored[1].model_copy(update={"key": "another-run/decision/0/x"}))
    lease = resumed(ledger, lease.run_id, store, ReceiptStore(tmp_path / "receipts"))
    assert ledger.attempt(attempt.key).state is AttemptState.LOST
    assert ledger.run(lease.run_id).spent == attempt.worst
