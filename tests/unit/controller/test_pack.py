"""The context pack renders the same facts the same way, and fits a measured budget."""

import json

import pytest

from orderwitness.controller.pack import (
    MAX_SUSPECTS,
    JobFacts,
    StateOption,
    Suspect,
    describe,
    estimate_tokens,
    pack,
)
from orderwitness.controller.steps import Actor, Step
from orderwitness.models.enums import Phase, ProbeResult
from orderwitness.models.handle import StateHandle
from orderwitness.prompts import SYSTEM, TASK, load
from orderwitness.providers.base import Message, Role
from orderwitness.tools.actions import DECISION, Tool
from orderwitness.tools.observe import Observed
from orderwitness.tools.registry import Refusal, ToolResult

FACTS = JobFacts(
    victim=4,
    predecessors=4,
    failure_phase=Phase.CALL,
    exception_type="builtins.AssertionError",
    suspects=(
        Suspect(
            test=2,
            score=4,
            reasons=("writes environment variable OW_STATE, which the victim names (line 7)",),
        ),
    ),
    states=(StateOption(id="H1", handle=StateHandle(kind="env", name="OW_STATE"), writers=(2,)),),
    decisions=12,
    executions=24,
)
OBSERVED = '{"actual_order":[2,4],"duration_ms":40,"event":"E1","outcome":"target_fail"}'


def probe_step(number: int, actor: Actor = Actor.MODEL, **args: object) -> Step:
    decision = DECISION.validate_json(
        json.dumps(
            {
                "action": "probe",
                "args": {"recipe": "pair", "ordered_ids": [2], "victim_id": 4, **args},
                "prediction": "the victim fails after test 2",
            }
        )
    )
    return Step(
        number=number,
        actor=actor,
        decision=decision,
        result=ToolResult(tool=Tool.PROBE, dispatched=True, output=OBSERVED),
    )


V1_SYSTEM, V1_TASK = load("system/v1"), load("task/v1")
"""The first prompts, which list every suspect and state handle; still loadable, never edited."""


def by_characters(messages: list[Message]) -> int:
    return sum(len(message.content) for message in messages) // 4


def test_the_prompts_are_versioned_files_with_stable_digests() -> None:
    system, task = load(SYSTEM), load(TASK)
    assert (system.name, task.name) == ("system/v2", "task/v2")
    assert (V1_SYSTEM.sha256[:12], V1_TASK.sha256[:12]) == ("220d411a5465", "43f0144fc1a3")
    assert system.sha256 == load(SYSTEM).sha256
    assert "$victim" in task.text
    with pytest.raises(ValueError, match="kind/version"):
        load("../etc/passwd")


def test_the_pack_states_the_facts_and_every_step() -> None:
    messages = pack(
        FACTS,
        [probe_step(1, Actor.POLICY), probe_step(2)],
        by_characters,
        system=V1_SYSTEM,
        task=V1_TASK,
    )
    assert [m.role for m in messages] == [Role.SYSTEM, Role.USER]
    assert messages[0].content == V1_SYSTEM.text
    text = messages[1].content
    assert "VICTIM: test 4" in text
    assert "TARGET FAILURE: builtins.AssertionError in the call phase" in text
    assert "EARLIER TESTS, IN CAPTURED ORDER: tests 0 to 3" in text
    assert "test 2 (score 4): writes environment variable OW_STATE" in text
    assert "H1 = env:OW_STATE, written by test 2" in text
    assert "1. policy: " in text
    assert "2. model: " in text
    assert "this is decision 2 of at most 12; 2 of 24 replays used" in text


def test_the_same_job_renders_the_same_prompt() -> None:
    steps = [probe_step(1), probe_step(2)]
    assert pack(FACTS, steps, by_characters) == pack(FACTS, list(steps), by_characters)


def test_a_step_line_shows_the_decision_its_prediction_and_the_observation() -> None:
    line = describe(probe_step(3))
    asked = {"action": "probe", "args": {"ordered_ids": [2], "recipe": "pair", "victim_id": 4}}
    assert line == (
        f"3. model: {json.dumps(asked, sort_keys=True, separators=(',', ':'))}"
        f' predicting "the victim fails after test 2" -> {OBSERVED}'
    )


def test_refusals_repeats_and_failures_say_what_happened() -> None:
    refused = Step(
        number=1,
        actor=Actor.MODEL,
        decision=None,
        result=ToolResult(
            tool=None, dispatched=False, code=Refusal.MALFORMED, message="the decision is not JSON"
        ),
    )
    assert describe(refused) == (
        "1. model: a reply -> refused, MALFORMED: the decision is not JSON"
    )
    repeat = Step(
        number=4,
        actor=Actor.MODEL,
        decision=probe_step(4).decision,
        result=probe_step(4).result,
        repeat_of=2,
    )
    assert describe(repeat).endswith(f"-> not run again, the same as step 2: {OBSERVED}")
    timed_out = Step(
        number=5,
        actor=Actor.MODEL,
        decision=probe_step(5).decision,
        result=ToolResult(
            tool=Tool.PROBE, dispatched=True, code="TIMEOUT", message="the replay hit its limit"
        ),
    )
    assert describe(timed_out).endswith("-> TIMEOUT: the replay hit its limit")


def test_the_oldest_steps_are_left_out_until_the_pack_fits() -> None:
    steps = [probe_step(number) for number in range(1, 41)]
    whole = by_characters(pack(FACTS, steps, by_characters, limit=10**6))
    limit = whole // 2
    messages = pack(FACTS, steps, by_characters, limit=limit)
    assert by_characters(messages) <= limit
    text = messages[1].content
    assert "earlier steps are not shown" in text
    assert "\n40. model:" in text
    assert "\n1. model:" not in text
    assert "VICTIM: test 4" in text
    assert "this is decision 41 of at most 12; 40 of 24 replays used" in text


def test_the_estimate_needs_no_model_and_rounds_up() -> None:
    messages = [Message(role=Role.USER, content="abcd"), Message(role=Role.USER, content="é")]
    assert estimate_tokens(messages) == (2 + 8) + (1 + 8)
    assert pack(FACTS, [probe_step(1)]) == pack(FACTS, [probe_step(1)], estimate_tokens)


def test_facts_that_alone_exceed_the_budget_are_still_returned_whole() -> None:
    messages = pack(FACTS, [probe_step(1)], by_characters, limit=1)
    assert "(1 earlier steps are not shown)" in messages[1].content
    assert "VICTIM: test 4" in messages[1].content


def test_the_suspect_list_is_bounded() -> None:
    many = tuple(
        Suspect(test=t, score=1, reasons=tuple(f"assigns m.a{r} (line {r + 1})" for r in range(5)))
        for t in range(30)
    )
    facts = FACTS.model_copy(update={"suspects": many, "predecessors": 30, "victim": 30})
    text = pack(facts, [], by_characters, system=V1_SYSTEM, task=V1_TASK)[1].content
    assert text.count("(score 1)") == MAX_SUSPECTS
    assert "assigns m.a0 (line 1); assigns m.a1 (line 2); assigns m.a2 (line 3); and 2 more" in text
    assert "steps so far:\nnone yet" in text


def observed_step(number: int, args: dict[str, object], seen: Observed) -> Step:
    decision = DECISION.validate_json(
        json.dumps({"action": "probe", "args": {"victim_id": 4, **args}})
    )
    return Step(
        number=number,
        actor=Actor.POLICY,
        decision=decision,
        result=ToolResult(tool=Tool.PROBE, dispatched=True, output=seen.model_dump_json()),
        observed=seen,
    )


def test_the_v2_task_names_the_witnessed_pair_and_the_handles_its_polluter_writes() -> None:
    facts = FACTS.model_copy(
        update={
            "states": (
                *FACTS.states,
                StateOption(id="H2", handle=StateHandle(kind="env", name="OW_OTHER"), writers=(1,)),
                StateOption(
                    id="H3", handle=StateHandle(kind="env", name="OW_DECOY"), writers=(1, 2)
                ),
            )
        }
    )
    system, task = load("system/v2"), load("task/v2")
    before = pack(facts, [], by_characters, system=system, task=task)[1].content
    assert "WITNESSED PAIR: none yet" in before
    assert "state handles the polluter writes, which a restore probe may name:\nnone yet" in before

    pair = Observed(
        event="E3", outcome=ProbeResult.TARGET_FAIL, actual_order=(2, 4), duration_ms=40
    )
    rescue = pair.model_copy(
        update={
            "event": "E4",
            "outcome": ProbeResult.PASS,
            "restored": "H3",
            "restore_changed": True,
        }
    )
    steps = [
        observed_step(1, {"recipe": "pair", "ordered_ids": [2]}, pair),
        observed_step(2, {"recipe": "restore", "ordered_ids": [2], "handle": "H3"}, rescue),
    ]
    text = pack(facts, steps, by_characters, system=system, task=task)[1].content
    assert (
        "WITNESSED PAIR: test 2, then the victim fails with the target failure (receipt E3)" in text
    )
    assert "test 2 (score 4): writes environment variable OW_STATE" in text
    assert "H1 = env:OW_STATE, written by test 2\n" in text
    assert "H3 = env:OW_DECOY, written by tests 1, 2 (restored in step 2; not again)" in text
    assert "H2 = env:OW_OTHER" not in text
