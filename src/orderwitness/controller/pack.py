"""The context pack: what one model decision is shown, rendered the same way every time.

The pack is rebuilt for every decision from the job's facts and its transcript, never from
earlier prompts, so it stays bounded and a resumed job renders exactly what the first pass
rendered. Everything in it is either the controller's own text or typed, validated data: test
and state handles, scores and the reasons the static reading gave, and observations that
hold outcomes, never output, paths or values.

The pack is fitted to a token budget by a local estimate, so a finished job can be rendered
again without its model; the metered call still measures the exact count before it reserves
anything. The facts always stay; when the steps do not fit, the oldest are left out and the
prompt says how many were.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from string import Template

from pydantic import Field

from orderwitness.controller.rules import restored, witnessed_pair
from orderwitness.controller.steps import OUTAGE, Actor, Step
from orderwitness.ledger.records import canonical_json
from orderwitness.models.base import StrictModel
from orderwitness.models.enums import Phase
from orderwitness.models.handle import StateHandle
from orderwitness.models.signature import ExceptionType
from orderwitness.prompts import SYSTEM, TASK, Prompt, load
from orderwitness.providers.base import Message, Role
from orderwitness.tools.actions import StateId, TestHandle, Tool

PACK_TOKENS = 2_560
"""A prompt's budget: twelve of them fit the blueprint's 32k input tokens for a whole job."""
MAX_SUSPECTS = 10
MAX_REASONS = 3


class Suspect(StrictModel):
    """An earlier test the static reading found writing shared state."""

    test: TestHandle
    score: int = Field(ge=1, le=4)
    reasons: tuple[str, ...] = Field(min_length=1)


class StateOption(StrictModel):
    """A state handle issued to the job, and the earlier tests that write it."""

    id: StateId
    handle: StateHandle
    writers: tuple[TestHandle, ...] = Field(min_length=1)


class JobFacts(StrictModel):
    """What every decision of one job is told, whatever has happened so far."""

    victim: TestHandle
    predecessors: int = Field(ge=1)
    """The earlier tests are handles 0 to predecessors - 1, in captured order."""
    failure_phase: Phase
    exception_type: ExceptionType
    suspects: tuple[Suspect, ...] = ()
    states: tuple[StateOption, ...] = ()
    decisions: int = Field(ge=1)
    """The job's limit on model decisions."""
    executions: int = Field(ge=1)
    """The job's limit on replays."""


Counter = Callable[[list[Message]], int]
BYTES_PER_TOKEN = 3
"""Code and JSON measured about 3 UTF-8 bytes a token on the pinned model, prose about 4."""
MESSAGE_TOKENS = 8
"""Allowance for the chat template's markers around each message."""


def estimate_tokens(messages: list[Message]) -> int:
    """An upper estimate of the tokens ``messages`` take, needing no model."""
    return sum(
        -(-len(message.content.encode()) // BYTES_PER_TOKEN) + MESSAGE_TOKENS
        for message in messages
    )


def pack(
    facts: JobFacts,
    steps: Sequence[Step],
    count: Counter = estimate_tokens,
    *,
    limit: int = PACK_TOKENS,
    system: Prompt | None = None,
    task: Prompt | None = None,
) -> list[Message]:
    """The messages for the next decision, leaving out the oldest steps until they fit.

    If even the facts alone do not fit, the smallest pack is returned; the metered call
    refuses it before anything is spent.
    """
    system = system or load(SYSTEM)
    task = task or load(TASK)
    omitted = 0
    while True:
        messages = render(facts, steps, omitted, system=system, task=task)
        if omitted == len(steps) or count(messages) <= limit:
            return messages
        omitted += 1


def render(
    facts: JobFacts,
    steps: Sequence[Step],
    omitted: int = 0,
    *,
    system: Prompt,
    task: Prompt,
) -> list[Message]:
    """The two messages, showing every step but the first ``omitted``."""
    decided = sum(step.actor is Actor.MODEL for step in steps)
    found = witnessed_pair(steps, facts.victim)
    shown = [describe(step) for step in steps[omitted:]]
    if omitted:
        shown.insert(0, f"({omitted} earlier steps are not shown)")
    text = Template(task.text).substitute(
        victim=facts.victim,
        failure=f"{facts.exception_type} in the {facts.failure_phase.value} phase",
        predecessors=_tests(facts.predecessors),
        suspects="\n".join(_suspect(s) for s in facts.suspects[:MAX_SUSPECTS]) or "none found",
        states="\n".join(_state(s) for s in facts.states) or "none",
        witnessed=_witnessed(found),
        polluter=_polluter(facts, found),
        candidates=_candidates(facts, steps, found),
        steps="\n".join(shown) or "none yet",
        decision=decided + 1,
        decisions=facts.decisions,
        replays=sum(step.replayed for step in steps),
        executions=facts.executions,
    )
    return [
        Message(role=Role.SYSTEM, content=system.text),
        Message(role=Role.USER, content=text),
    ]


def describe(step: Step) -> str:
    """One line per step: who decided, what was asked, and what came back."""
    if step.decision is None:
        asked = "a decision that was not answered" if step.result.code == OUTAGE else "a reply"
    else:
        asked = canonical_json(step.decision.model_dump(mode="json", include={"action", "args"}))
        if step.decision.prediction:
            asked += f" predicting {canonical_json(step.decision.prediction)}"
    result = step.result
    if step.repeat_of is not None:
        seen = f"not run again, the same as step {step.repeat_of}: {_outcome(step)}"
    elif result.code == OUTAGE:
        seen = f"{OUTAGE}: {result.message}"
    elif not result.dispatched:
        seen = f"refused, {result.code}: {result.message}"
    else:
        seen = _outcome(step)
    return f"{step.number}. {step.actor.value}: {asked} -> {seen}"


def _outcome(step: Step) -> str:
    result = step.result
    if not result.ok:
        return f"{result.code}: {result.message}"
    if result.tool is Tool.SUBMIT:
        return "accepted"
    return result.output + (" (truncated)" if result.truncated else "")


def _tests(count: int) -> str:
    return "test 0" if count == 1 else f"tests 0 to {count - 1}"


def _suspect(suspect: Suspect) -> str:
    reasons = "; ".join(suspect.reasons[:MAX_REASONS])
    more = len(suspect.reasons) - MAX_REASONS
    if more > 0:
        reasons += f"; and {more} more"
    return f"test {suspect.test} (score {suspect.score}): {reasons}"


def _state(option: StateOption) -> str:
    writers = ", ".join(str(test) for test in option.writers)
    noun = "test" if len(option.writers) == 1 else "tests"
    return f"{option.id} = {option.handle}, written by {noun} {writers}"


def _witnessed(found: tuple[int, str] | None) -> str:
    if found is None:
        return "none yet"
    polluter, event = found
    return f"test {polluter}, then the victim fails with the target failure (receipt {event})"


def _polluter(facts: JobFacts, found: tuple[int, str] | None) -> str:
    if found is None:
        return "no polluter has been witnessed yet"
    suspect = next((s for s in facts.suspects if s.test == found[0]), None)
    return "nothing" if suspect is None else _suspect(suspect)


def _candidates(facts: JobFacts, steps: Sequence[Step], found: tuple[int, str] | None) -> str:
    """The handles the witnessed polluter writes, each marked once it has been restored."""
    if found is None:
        return "none yet"
    tried = restored(steps, found[0])
    lines = []
    for option in facts.states:
        if found[0] not in option.writers:
            continue
        step = tried.get(option.id)
        mark = "" if step is None else f" (restored in step {step.number}; not again)"
        lines.append(_state(option) + mark)
    return "\n".join(lines) or "none"
