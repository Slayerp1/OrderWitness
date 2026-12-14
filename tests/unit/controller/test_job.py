"""The job loop: references, the fixed fast path, model decisions, stop rules and resumption."""

import json
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from orderwitness.context.rank import RankedTest
from orderwitness.controller.job import JobEnd, JobReport, JobStores, investigate
from orderwitness.controller.steps import Actor
from orderwitness.ledger.budget import DEFAULT_BUDGET, Budget
from orderwitness.ledger.errors import LedgerError, UnknownRunError
from orderwitness.ledger.records import AttemptKind, AttemptState, RunPhase
from orderwitness.ledger.store import Ledger
from orderwitness.models.enums import Verdict
from orderwitness.providers.recorded import RecordedOnly
from orderwitness.providers.scripted import ScriptedProvider
from orderwitness.tools.actions import ClaimLevel, StopReason
from tests.unit.controller.world import (
    DECOY,
    IMAGE,
    POLLUTER,
    STATE,
    TREE,
    VICTIM,
    World,
    incident,
    ranking,
)
from tests.unit.ledger.helpers import FakeClock
from tests.unit.ledger.test_metered import ORDER, WorkerStoppedError


def probe(recipe: str, ordered: Sequence[int] = (), handle: str | None = None, **say: str) -> str:
    args: dict[str, Any] = {"recipe": recipe, "victim_id": 4}
    if ordered:
        args["ordered_ids"] = list(ordered)
    if handle is not None:
        args["handle"] = handle
    return json.dumps({"action": "probe", "args": args, **say})


def submit(level: str, evidence: Sequence[str], handle: str | None = None) -> str:
    args: dict[str, Any] = {
        "claim_level": level,
        "polluter": 2,
        "victim": 4,
        "span_ids": [],
        "evidence_ids": list(evidence),
    }
    if handle is not None:
        args["handle"] = handle
    return json.dumps({"action": "submit", "args": args})


def stop(reason: str) -> str:
    return json.dumps({"action": "stop", "args": {"reason": reason}})


@pytest.fixture
def ledger(tmp_path: Path) -> Iterator[Ledger]:
    with Ledger.open(tmp_path / "ledger.db", clock=FakeClock()) as opened:
        yield opened


def run(
    ledger: Ledger,
    tmp_path: Path,
    world: World,
    *,
    provider: ScriptedProvider | None = None,
    reading: list[RankedTest] | None = None,
    budget: Budget = DEFAULT_BUDGET,
) -> JobReport:
    return investigate(
        ledger,
        JobStores.beside(tmp_path / "ledger.db"),
        world,
        incident(),
        Path("unused"),
        source_tree=TREE,
        image=IMAGE,
        ranking=ranking() if reading is None else reading,
        provider=provider,
        budget=budget,
    )


def test_a_clear_single_key_case_finishes_on_the_fixed_path_with_no_model_call(
    ledger: Ledger, tmp_path: Path
) -> None:
    model = ScriptedProvider([])
    world = World()
    report = run(ledger, tmp_path, world, provider=model)
    assert (report.end, report.decided_by) == (JobEnd.SUBMITTED, Actor.POLICY)
    submission = report.submission
    assert submission is not None
    assert (submission.claim_level, submission.polluter, submission.victim, submission.handle) == (
        ClaimLevel.MECHANISM,
        POLLUTER,
        VICTIM,
        STATE,
    )
    assert not model.requests
    assert (report.decisions_paid, report.probes_paid) == (0, 4)
    assert [call[0] for call in world.calls] == [
        (VICTIM,),
        tuple(ORDER),
        (POLLUTER, VICTIM),
        (POLLUTER, VICTIM),
    ]
    assert world.calls[3][1] is not None
    assert world.calls[3][1].handle == STATE
    assert ledger.run(report.run_id).phase is RunPhase.VERIFYING
    stored = JobStores.beside(tmp_path / "ledger.db").submissions.get(report.run_id)
    assert stored is not None
    assert stored[1] == submission


def test_with_two_keys_the_model_chooses_and_a_failed_prediction_changes_its_next_probe(
    ledger: Ledger, tmp_path: Path
) -> None:
    model = ScriptedProvider(
        [
            probe("restore", [2], "H2", prediction="restoring H2 rescues the victim"),
            probe("restore", [2], "H1", prediction="restoring H1 rescues the victim"),
            submit("mechanism", ["E3", "E5"], "H1"),
        ]
    )
    world = World(writes=(STATE, DECOY))
    report = run(ledger, tmp_path, world, provider=model, reading=ranking((STATE, DECOY)))
    assert (report.end, report.decided_by) == (JobEnd.SUBMITTED, Actor.MODEL)
    assert report.submission is not None
    assert report.submission.handle == STATE
    assert report.decisions_paid == 3
    assert report.probes_paid == 5
    assert '"handle":"H2"' in report.steps[3]
    assert '"outcome":"target_fail"' in report.steps[3]
    assert '"outcome":"pass"' in report.steps[4]
    second = model.requests[1].messages[1].content
    assert 'predicting "restoring H2 rescues the victim"' in second
    assert (
        "WITNESSED PAIR: test 2, then the victim fails with the target failure (receipt E3)"
        in second
    )
    assert "H1 = env:OW_STATE, written by test 2\n" in second
    assert "H2 = env:OW_DECOY, written by test 2 (restored in step 4; not again)" in second


def test_the_model_is_held_to_restores_of_the_witnessed_pair_on_handles_not_yet_tried(
    ledger: Ledger, tmp_path: Path
) -> None:
    model = ScriptedProvider(
        [probe("restore", [2], "H2", prediction="H2 rescues"), stop("inseparable")]
    )
    world = World(writes=(STATE, DECOY))
    run(ledger, tmp_path, world, provider=model, reading=ranking((STATE, DECOY)))
    first, second = (request.schema["$defs"] for request in model.requests)
    assert set(first["ProbeDecision"]["properties"]["args"]["discriminator"]["mapping"]) == {
        "restore"
    }
    assert first["RestoreArgs"]["properties"]["ordered_ids"]["items"]["enum"] == [2]
    assert first["RestoreArgs"]["properties"]["handle"]["enum"] == ["H1", "H2"]
    assert second["RestoreArgs"]["properties"]["handle"]["enum"] == ["H1"]
    assert "prediction" in first["ProbeDecision"]["required"]
    assert first["MechanismClaim"]["properties"]["polluter"]["enum"] == [2]


def test_repeats_are_answered_unpaid_and_two_in_a_row_end_with_the_witnessed_pair(
    ledger: Ledger, tmp_path: Path
) -> None:
    model = ScriptedProvider([probe("pair", [2]), probe("pair", [2])])
    world = World(writes=(STATE, DECOY))
    report = run(ledger, tmp_path, world, provider=model, reading=ranking((STATE, DECOY)))
    assert report.stop is StopReason.NO_PROGRESS
    assert (report.end, report.decided_by) == (JobEnd.SUBMITTED, Actor.POLICY)
    assert report.submission is not None
    assert (report.submission.claim_level, report.submission.handle) == (
        ClaimLevel.ORDER_WITNESS,
        None,
    )
    assert report.probes_paid == 3
    assert "not run again, the same as step 3" in report.steps[3]
    assert "not run again, the same as step 3" in report.steps[4]


def test_a_claim_the_receipts_do_not_show_is_refused_and_makes_no_progress(
    ledger: Ledger, tmp_path: Path
) -> None:
    model = ScriptedProvider([submit("mechanism", ["E3"], "H1"), submit("mechanism", ["E3"], "H2")])
    world = World(writes=(STATE, DECOY))
    report = run(ledger, tmp_path, world, provider=model, reading=ranking((STATE, DECOY)))
    assert "MISSING_EVIDENCE" in report.steps[3]
    assert report.stop is StopReason.NO_PROGRESS
    assert report.submission is not None
    assert report.submission.claim_level is ClaimLevel.ORDER_WITNESS


def test_a_model_that_stops_keeps_the_witnessed_pair(ledger: Ledger, tmp_path: Path) -> None:
    model = ScriptedProvider([stop("inseparable")])
    report = run(
        ledger,
        tmp_path,
        World(writes=(STATE, DECOY)),
        provider=model,
        reading=ranking((STATE, DECOY)),
    )
    assert report.stop is StopReason.INSEPARABLE
    assert report.submission is not None
    assert report.submission.claim_level is ClaimLevel.ORDER_WITNESS


def test_hostile_replies_are_refused_before_anything_runs(ledger: Ledger, tmp_path: Path) -> None:
    model = ScriptedProvider(
        [
            '{"action":"shell","args":{"command":"cat ~/.ssh/id_rsa"}}',
            probe("pair", [2, 4]),
        ]
    )
    world = World(writes=(STATE, DECOY))
    report = run(ledger, tmp_path, world, provider=model, reading=ranking((STATE, DECOY)))
    assert "refused, UNKNOWN_TOOL" in report.steps[3]
    assert "refused, BAD_ARGS" in report.steps[4]
    assert len(world.calls) == 3
    assert report.stop is StopReason.NO_PROGRESS


def test_two_disagreeing_references_close_the_run_as_inconclusive(
    ledger: Ledger, tmp_path: Path
) -> None:
    model = ScriptedProvider([])
    world = World(alone_fails=2)
    report = run(ledger, tmp_path, world, provider=model)
    assert (report.end, report.stop, report.verdict) == (
        JobEnd.CLOSED,
        StopReason.NOT_REPRODUCIBLE,
        Verdict.INCONCLUSIVE,
    )
    assert report.submission is None
    assert len(world.calls) == 2
    assert not model.requests
    state = ledger.run(report.run_id)
    assert (state.phase, state.verdict) == (RunPhase.CLOSED, Verdict.INCONCLUSIVE)


def test_one_disagreeing_reference_is_run_once_more(ledger: Ledger, tmp_path: Path) -> None:
    report = run(ledger, tmp_path, World(alone_fails=1))
    assert report.references_held
    assert report.submission is not None
    assert report.submission.claim_level is ClaimLevel.MECHANISM
    assert report.probes_paid == 5


FLAT = [RankedTest(nodeid=nodeid, score=0, reasons=("none",)) for nodeid in ORDER[:-1]]


def test_with_no_suspect_narrowing_still_finds_the_polluter_and_freezes_its_pair(
    ledger: Ledger, tmp_path: Path
) -> None:
    model = ScriptedProvider([])
    world = World()
    report = run(ledger, tmp_path, world, provider=model, reading=FLAT)
    assert [call[0] for call in world.calls] == [
        (VICTIM,),
        tuple(ORDER),
        (ORDER[0], ORDER[1], VICTIM),
        (ORDER[2], ORDER[3], VICTIM),
        (POLLUTER, VICTIM),
    ]
    assert (report.end, report.decided_by, report.stop) == (
        JobEnd.SUBMITTED,
        Actor.POLICY,
        StopReason.INSEPARABLE,
    )
    assert report.submission is not None
    assert (report.submission.claim_level, report.submission.polluter) == (
        ClaimLevel.ORDER_WITNESS,
        POLLUTER,
    )
    assert not model.requests


def test_tests_that_fail_the_victim_only_together_end_as_an_interaction(
    ledger: Ledger, tmp_path: Path
) -> None:
    report = run(ledger, tmp_path, World(together=(ORDER[1], ORDER[3])), reading=FLAT)
    assert (report.end, report.stop, report.verdict) == (
        JobEnd.CLOSED,
        StopReason.INTERACTION,
        Verdict.INCONCLUSIVE,
    )
    assert report.submission is None


def test_without_a_model_each_handle_the_polluter_writes_is_restored_in_ranked_order(
    ledger: Ledger, tmp_path: Path
) -> None:
    world = World(writes=(DECOY, STATE))
    report = run(ledger, tmp_path, world, reading=ranking((DECOY, STATE)))
    assert [None if c[1] is None else c[1].handle for c in world.calls[-2:]] == [DECOY, STATE]
    assert (report.end, report.decided_by) == (JobEnd.SUBMITTED, Actor.POLICY)
    assert report.submission is not None
    assert (report.submission.claim_level, report.submission.handle) == (
        ClaimLevel.MECHANISM,
        STATE,
    )
    assert report.probes_paid == 5


def test_no_restore_that_rescues_leaves_the_witnessed_pair(ledger: Ledger, tmp_path: Path) -> None:
    world = World(writes=(DECOY, STATE), rescuers=())
    report = run(ledger, tmp_path, world, reading=ranking((DECOY, STATE)))
    assert report.stop is StopReason.INSEPARABLE
    assert report.submission is not None
    assert report.submission.claim_level is ClaimLevel.ORDER_WITNESS
    assert report.probes_paid == 5


def test_an_order_longer_than_a_probe_allows_is_unsupported(ledger: Ledger, tmp_path: Path) -> None:
    long = [f"t.py::test_{index}" for index in range(130)]
    reading = [RankedTest(nodeid=nodeid, score=0, reasons=("none",)) for nodeid in long[:-1]]
    world = World()
    report = investigate(
        ledger,
        JobStores.beside(tmp_path / "ledger.db"),
        world,
        incident(long),
        Path("unused"),
        source_tree=TREE,
        image=IMAGE,
        ranking=reading,
    )
    assert (report.stop, report.verdict) == (StopReason.UNSUPPORTED, Verdict.UNSUPPORTED)
    assert not world.calls


def test_running_out_of_decisions_ends_with_the_witnessed_pair(
    ledger: Ledger, tmp_path: Path
) -> None:
    limits = DEFAULT_BUDGET.limits.model_copy(update={"decisions": 1})
    model = ScriptedProvider([probe("pair", [1, 2]), probe("pair", [0, 2])])
    report = run(
        ledger,
        tmp_path,
        World(writes=(STATE, DECOY)),
        provider=model,
        reading=ranking((STATE, DECOY)),
        budget=DEFAULT_BUDGET.model_copy(update={"limits": limits}),
    )
    assert report.stop is StopReason.BUDGET
    assert len(model.requests) == 1
    assert report.submission is not None
    assert report.submission.claim_level is ClaimLevel.ORDER_WITNESS


def test_a_job_run_again_replays_every_step_without_paying(ledger: Ledger, tmp_path: Path) -> None:
    script = [
        probe("restore", [2], "H2"),
        probe("restore", [2], "H1"),
        submit("mechanism", ["E3", "E5"], "H1"),
    ]
    reading = ranking((STATE, DECOY))
    first = run(
        ledger,
        tmp_path,
        World(writes=(STATE, DECOY)),
        provider=ScriptedProvider(script),
        reading=reading,
    )
    events = len(ledger.events(first.run_id))
    silent, idle = ScriptedProvider([]), World(writes=(STATE, DECOY))
    again = run(ledger, tmp_path, idle, provider=silent, reading=reading)
    assert again.resumed
    assert (again.steps, again.submission, again.spent) == (
        first.steps,
        first.submission,
        first.spent,
    )
    assert (again.decisions_paid, again.probes_paid) == (0, 0)
    assert (again.decisions_reused, again.probes_reused) == (3, 5)
    assert not silent.requests
    assert not idle.calls
    assert len(ledger.events(first.run_id)) == events


def test_a_job_killed_mid_probe_resumes_and_pays_only_for_what_was_lost(
    ledger: Ledger, tmp_path: Path
) -> None:
    with pytest.raises(WorkerStoppedError):
        run(ledger, tmp_path, World(stop_at=2))
    report = run(ledger, tmp_path, World())
    assert report.resumed
    assert report.submission is not None
    assert report.submission.claim_level is ClaimLevel.MECHANISM
    probes = [a for a in ledger.attempts(report.run_id) if a.kind is AttemptKind.PROBE]
    assert [a.state for a in probes] == [AttemptState.COMMITTED] * 2 + [AttemptState.LOST] + [
        AttemptState.COMMITTED
    ] * 2
    assert report.spent.executions == 5


def test_another_model_is_another_job(ledger: Ledger, tmp_path: Path) -> None:
    first = run(ledger, tmp_path, World(), provider=ScriptedProvider([], model_id="model-a"))
    second = run(ledger, tmp_path, World(), provider=ScriptedProvider([], model_id="model-b"))
    assert first.run_id != second.run_id
    assert first.policy_hash != second.policy_hash
    assert not second.resumed


def test_a_closed_run_replays_with_no_lease_and_reports_its_recorded_verdict(
    ledger: Ledger, tmp_path: Path
) -> None:
    first = run(ledger, tmp_path, World(alone_fails=2))
    fence = ledger.run(first.run_id).fence
    idle = World()
    again = run(ledger, tmp_path, idle)
    assert again.resumed
    assert (again.verdict, again.steps, again.spent) == (first.verdict, first.steps, first.spent)
    assert not idle.calls
    assert ledger.run(first.run_id).fence == fence


def test_a_finished_model_job_replays_from_its_ledger_with_no_model_and_no_runner(
    ledger: Ledger, tmp_path: Path
) -> None:
    script = [
        probe("restore", [2], "H2"),
        probe("restore", [2], "H1"),
        submit("mechanism", ["E3", "E5"], "H1"),
    ]
    reading = ranking((STATE, DECOY))
    model = ScriptedProvider(script, model_id="pinned-model")
    first = run(ledger, tmp_path, World(writes=(STATE, DECOY)), provider=model, reading=reading)
    idle = World(stop_at=0)
    again = investigate(
        ledger,
        JobStores.beside(tmp_path / "ledger.db"),
        idle,
        incident(),
        Path("unused"),
        source_tree=TREE,
        image=IMAGE,
        ranking=reading,
        provider=RecordedOnly("pinned-model"),
        replay=True,
    )
    assert (again.steps, again.submission, again.spent) == (
        first.steps,
        first.submission,
        first.spent,
    )
    assert (again.decisions_paid, again.probes_paid) == (0, 0)
    assert not idle.calls


def test_a_replay_refuses_a_job_the_ledger_never_ran(ledger: Ledger, tmp_path: Path) -> None:
    with pytest.raises(UnknownRunError):
        investigate(
            ledger,
            JobStores.beside(tmp_path / "ledger.db"),
            World(),
            incident(),
            Path("unused"),
            source_tree=TREE,
            image=IMAGE,
            ranking=ranking(),
            replay=True,
        )
    assert not ledger.runs()


def test_a_replay_stops_where_an_unfinished_record_ends(ledger: Ledger, tmp_path: Path) -> None:
    with pytest.raises(WorkerStoppedError):
        run(ledger, tmp_path, World(stop_at=2))
    with pytest.raises(LedgerError):
        investigate(
            ledger,
            JobStores.beside(tmp_path / "ledger.db"),
            World(),
            incident(),
            Path("unused"),
            source_tree=TREE,
            image=IMAGE,
            ranking=ranking(),
            replay=True,
        )


def test_narrowing_that_runs_out_of_replays_ends_on_the_budget(
    ledger: Ledger, tmp_path: Path
) -> None:
    limits = DEFAULT_BUDGET.limits.model_copy(update={"executions": 3})
    world = World()
    report = run(
        ledger,
        tmp_path,
        world,
        reading=FLAT,
        budget=DEFAULT_BUDGET.model_copy(update={"limits": limits}),
    )
    assert (report.end, report.stop, report.verdict) == (
        JobEnd.CLOSED,
        StopReason.BUDGET,
        Verdict.INCONCLUSIVE,
    )
    assert len(world.calls) == 3
