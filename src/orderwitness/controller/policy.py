"""The fixed policy: the decisions the controller takes itself, before any model is asked.

They are the blueprint's cheap path. A job first checks its references (the victim alone,
then the captured order). Then, if the static reading points at one test above all others
and that test writes exactly one state handle, the policy runs that pair and that restore,
and submits the mechanism if both show it: an accepted simple case finishes without a model.
Anything less clear is left to the model, which sees every policy step in its context.

Policy decisions are typed :class:`Decision` objects and go through the same registry and
handlers as a model's, so they are checked and paid for the same way.
"""

from __future__ import annotations

from collections.abc import Sequence

from orderwitness.context.rank import RankedTest
from orderwitness.tools.actions import (
    AloneArgs,
    ClaimLevel,
    MechanismClaim,
    PairArgs,
    ProbeDecision,
    ProbeRecipe,
    RestoreArgs,
    SubmitDecision,
    Tool,
    WitnessClaim,
)

CLEAR_SCORE = 3
"""The least score that makes a suspect clear: it writes an environment key named literally."""


def alone(victim: int) -> ProbeDecision:
    return ProbeDecision(
        action=Tool.PROBE,
        args=AloneArgs(recipe=ProbeRecipe.ALONE, victim_id=victim),
        prediction="the victim passes alone",
    )


def captured(predecessors: int, victim: int) -> ProbeDecision:
    return ProbeDecision(
        action=Tool.PROBE,
        args=PairArgs(
            recipe=ProbeRecipe.PAIR, victim_id=victim, ordered_ids=tuple(range(predecessors))
        ),
        prediction="the victim fails after the captured order, as in the incident",
    )


def pair(polluter: int, victim: int) -> ProbeDecision:
    return ProbeDecision(
        action=Tool.PROBE,
        args=PairArgs(recipe=ProbeRecipe.PAIR, victim_id=victim, ordered_ids=(polluter,)),
        prediction=f"the victim fails after test {polluter} alone",
    )


def restore(polluter: int, victim: int, handle: str) -> ProbeDecision:
    return ProbeDecision(
        action=Tool.PROBE,
        args=RestoreArgs(
            recipe=ProbeRecipe.RESTORE, victim_id=victim, ordered_ids=(polluter,), handle=handle
        ),
        prediction=f"restoring {handle} after test {polluter} rescues the victim",
    )


def witness(polluter: int, victim: int, evidence: Sequence[str]) -> SubmitDecision:
    return SubmitDecision(
        action=Tool.SUBMIT,
        args=WitnessClaim(
            claim_level=ClaimLevel.ORDER_WITNESS,
            polluter=polluter,
            victim=victim,
            span_ids=(),
            evidence_ids=tuple(evidence),
        ),
        short_reason="the best pair the search witnessed",
    )


def mechanism(polluter: int, victim: int, handle: str, evidence: Sequence[str]) -> SubmitDecision:
    return SubmitDecision(
        action=Tool.SUBMIT,
        args=MechanismClaim(
            claim_level=ClaimLevel.MECHANISM,
            polluter=polluter,
            victim=victim,
            handle=handle,
            span_ids=(),
            evidence_ids=tuple(evidence),
        ),
        short_reason="the pair failed and restoring the one handle its polluter writes rescued it",
    )


def clear_suspect(ranking: Sequence[RankedTest]) -> int | None:
    """The position of the one earlier test that outscores every other, if it scores enough."""
    if not ranking:
        return None
    best = max(test.score for test in ranking)
    leaders = [index for index, test in enumerate(ranking) if test.score == best]
    return leaders[0] if best >= CLEAR_SCORE and len(leaders) == 1 else None
