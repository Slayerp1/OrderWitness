"""Fault injection: a worker process dies around a model call, and the next one settles it."""

import subprocess
import sys
from pathlib import Path

import pytest

from orderwitness.ledger.budget import ZERO, Charge
from orderwitness.ledger.decisions import DecisionStore, MeteredDecisions
from orderwitness.ledger.metered import ReceiptStore
from orderwitness.ledger.records import AttemptKind, AttemptState
from orderwitness.ledger.resume import any_receipt, resume
from orderwitness.ledger.store import Ledger
from orderwitness.providers.base import Message, Role
from orderwitness.providers.scripted import ScriptedProvider, tokens
from tests.unit.ledger.test_crash import BINDING, prepared

STOP = '{"action": "stop", "args": {"reason": "budget"}}'
MESSAGES = (Message(role=Role.USER, content="Victim 1 fails after 0."),)

WORKER = """
import os, sys
from pathlib import Path
from orderwitness.ledger.decisions import DecisionStore, MeteredDecisions
from orderwitness.ledger.store import Ledger
from orderwitness.providers.base import Message, Role
from orderwitness.providers.scripted import ScriptedProvider

path, run_id, stop, reply = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]

class DiesWhileAnswering(ScriptedProvider):
    def decide(self, messages, schema, limits):
        os._exit(9)

class DiesAfterWriting(DecisionStore):
    def put(self, key, receipt):
        super().put(key, receipt)
        os._exit(9)

ledger = Ledger.open(path)
lease = ledger.claim(run_id, "worker-a", ttl_ms=600_000)
provider = DiesWhileAnswering([]) if stop == "during-call" else ScriptedProvider([reply])
kind = DiesAfterWriting if stop == "after-reply" else DecisionStore
store = kind(Path(str(path) + ".decisions"))
metered = MeteredDecisions(provider, ledger, store, run_id=run_id, lease=lease, ttl_ms=600_000)
metered.decide([Message(role=Role.USER, content="Victim 1 fails after 0.")], {})
os._exit(0)
"""


def kill_worker(path: Path, run_id: str, stop: str) -> None:
    died = subprocess.run(
        [sys.executable, "-c", WORKER, str(path), run_id, stop, STOP],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert died.returncode == 9, died.stderr


def stores(path: Path) -> tuple[DecisionStore, ReceiptStore]:
    return DecisionStore(Path(f"{path}.decisions")), ReceiptStore(Path(f"{path}.receipts"))


def resumed(ledger: Ledger, run_id: str, path: Path) -> None:
    replies, probes = stores(path)
    resume(
        ledger,
        run_id,
        worker="worker-a",
        binding=BINDING,
        find_receipt=any_receipt(probes.find, replies.find),
        ttl_ms=600_000,
    )


def test_a_worker_killed_while_the_model_answers_has_spent_the_worst_case(
    ledger_path: Path,
) -> None:
    run_id = prepared(ledger_path)
    kill_worker(ledger_path, run_id, "during-call")
    with Ledger.open(ledger_path) as ledger:
        (attempt,) = ledger.attempts(run_id)
        assert (attempt.kind, attempt.state) == (AttemptKind.DECISION, AttemptState.DISPATCHED)
        resumed(ledger, run_id, ledger_path)
        state = ledger.run(run_id)
        assert ledger.attempt(attempt.key).state is AttemptState.LOST
        assert (state.spent, state.reserved) == (attempt.worst, ZERO)


def test_a_worker_killed_after_storing_the_reply_costs_what_the_reply_cost(
    ledger_path: Path,
) -> None:
    run_id = prepared(ledger_path)
    kill_worker(ledger_path, run_id, "after-reply")
    with Ledger.open(ledger_path) as ledger:
        (attempt,) = ledger.attempts(run_id)
        assert attempt.state is AttemptState.DISPATCHED
        resumed(ledger, run_id, ledger_path)
        provider = ScriptedProvider([])
        used = Charge(
            decisions=1,
            input_tokens=provider.count_tokens(MESSAGES, {}),
            output_tokens=tokens(STOP),
        )
        assert ledger.attempt(attempt.key).actual == used
        assert ledger.run(run_id).spent == used
        lease = ledger.claim(run_id, "worker-a", ttl_ms=600_000)
        replies, _ = stores(ledger_path)
        again = MeteredDecisions(
            provider, ledger, replies, run_id=run_id, lease=lease, ttl_ms=600_000
        ).decide(MESSAGES, {})
        assert again.reused
        assert not provider.requests


@pytest.mark.parametrize("stop", ["during-call", "after-reply"])
def test_no_crash_around_a_call_leaves_anything_reserved(ledger_path: Path, stop: str) -> None:
    run_id = prepared(ledger_path)
    kill_worker(ledger_path, run_id, stop)
    with Ledger.open(ledger_path) as ledger:
        resumed(ledger, run_id, ledger_path)
        assert ledger.run(run_id).reserved == ZERO
        assert not ledger.attempts(
            run_id, frozenset({AttemptState.RESERVED, AttemptState.DISPATCHED})
        )
