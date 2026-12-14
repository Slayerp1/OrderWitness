"""The stop rules and the fixed policy's own decisions."""

import pytest

from orderwitness.context.rank import RankedTest
from orderwitness.controller import policy
from orderwitness.controller.rules import NoProgress, holds, restored, witnessed_pair
from orderwitness.controller.steps import Actor, Step, action_key
from orderwitness.models.enums import ProbeResult
from orderwitness.tools.actions import DECISION, Decision, Tool
from orderwitness.tools.registry import Refusal, ToolResult
from tests.unit.controller.test_submit import seen

OK = ToolResult(tool=Tool.PROBE, dispatched=True, output="{}")
REFUSED = ToolResult(tool=None, dispatched=False, code=Refusal.MALFORMED, message="not JSON")


def step(
    number: int,
    result: ToolResult = OK,
    *,
    outcome: ProbeResult = ProbeResult.TARGET_FAIL,
    order: tuple[int, ...] = (2, 4),
    repeat_of: int | None = None,
    **extra: object,
) -> Step:
    observed = seen(f"E{number}", outcome, order, **extra) if result.tool is Tool.PROBE else None
    return Step(
        number=number,
        actor=Actor.MODEL,
        decision=policy.pair(2, 4),
        result=result,
        repeat_of=repeat_of,
        observed=observed if result.dispatched else None,
    )


def test_a_reference_holds_only_on_a_clean_run_with_the_expected_outcome() -> None:
    assert holds(step(1), ProbeResult.TARGET_FAIL)
    assert not holds(step(1, outcome=ProbeResult.PASS), ProbeResult.TARGET_FAIL)
    timed_out = ToolResult(tool=Tool.PROBE, dispatched=True, code="TIMEOUT", message="limit")
    assert not holds(step(1, timed_out), ProbeResult.TARGET_FAIL)
    assert not holds(step(1, REFUSED), ProbeResult.TARGET_FAIL)


def test_two_steps_in_a_row_without_progress_end_the_search() -> None:
    rule = NoProgress()
    assert not rule.record(step(1, REFUSED))
    assert not rule.record(step(2))
    assert not rule.record(step(3, repeat_of=2))
    assert rule.record(step(4, REFUSED))


def test_a_refused_submission_is_no_progress_but_a_failed_probe_is() -> None:
    refused = ToolResult(
        tool=Tool.SUBMIT, dispatched=True, code="MISSING_EVIDENCE", message="no pair"
    )
    timed_out = ToolResult(tool=Tool.PROBE, dispatched=True, code="TIMEOUT", message="limit")
    assert not step(1, refused).progressed
    assert step(2, timed_out).progressed


def test_the_witnessed_pair_is_the_first_clean_failing_pair() -> None:
    steps = [
        step(1, outcome=ProbeResult.PASS, order=(4,)),
        step(2, order=(0, 1, 2, 3, 4)),
        step(3, outcome=ProbeResult.PASS, order=(2, 4), restored="H1", restore_changed=True),
        step(4, order=(1, 4), unexpected_nodes=1),
        step(5, order=(2, 4)),
        step(6, order=(3, 4)),
    ]
    assert witnessed_pair(steps, 4) == (2, "E5")
    assert witnessed_pair(steps[:4], 4) is None


def ranked(*scores: int) -> tuple[RankedTest, ...]:
    return tuple(
        RankedTest(nodeid=f"t.py::test_{index}", score=score, reasons=("r",))
        for index, score in enumerate(scores)
    )


@pytest.mark.parametrize(
    ("scores", "clear"),
    [((0, 4, 3, 1), 1), ((3, 0, 0), 0), ((4, 4, 0), None), ((2, 1, 0), None), ((), None)],
)
def test_a_suspect_is_clear_only_when_it_alone_scores_highest_and_enough(
    scores: tuple[int, ...], clear: int | None
) -> None:
    assert policy.clear_suspect(ranked(*scores)) == clear


@pytest.mark.parametrize(
    "decision",
    [
        policy.alone(4),
        policy.captured(4, 4),
        policy.pair(2, 4),
        policy.restore(2, 4, "H1"),
        policy.witness(2, 4, ["E1"]),
        policy.mechanism(2, 4, "H1", ["E1", "E2"]),
    ],
    ids=["alone", "captured", "pair", "restore", "witness", "mechanism"],
)
def test_policy_decisions_are_decisions_a_model_could_have_written(decision: Decision) -> None:
    written = decision.model_dump_json()
    assert action_key(DECISION.validate_json(written)) == action_key(decision)


def test_a_restore_is_tried_once_dispatched_on_the_polluter_alone() -> None:
    def restoring(number: int, handle: str, polluter: int, result: ToolResult = OK) -> Step:
        return Step(
            number=number,
            actor=Actor.MODEL,
            decision=policy.restore(polluter, 4, handle),
            result=result,
        )

    timed_out = ToolResult(tool=Tool.PROBE, dispatched=True, code="TIMEOUT", message="slow")
    steps = [
        restoring(1, "H1", 2),
        restoring(2, "H2", 2, REFUSED),
        restoring(3, "H3", 1),
        restoring(4, "H4", 2, timed_out),
        restoring(5, "H1", 2),
    ]
    assert {handle: s.number for handle, s in restored(steps, 2).items()} == {"H1": 1, "H4": 4}
