"""The fixed policy: the decisions the controller takes itself, before any model is asked.

They are the blueprint's cheap path. A job first checks its references (the victim alone,
then the captured order), then narrows the captured order to one polluter the way ranked
search does: the static reading's suspect tiers first, then order-preserving narrowing.
On the witnessed pair it restores the state handles the polluter writes, in ranked order,
and submits the mechanism when one rescues the victim. When the polluter writes several,
a model, if the job has one, chooses which to restore instead; it sees every policy step.

Policy decisions are typed :class:`Decision` objects and go through the same registry and
handlers as a model's, so they are checked and paid for the same way.
"""

from __future__ import annotations

from collections.abc import Sequence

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


def subset(tests: Sequence[int], victim: int) -> ProbeDecision:
    """Some of the earlier tests, in captured order, then the victim: one narrowing step."""
    if len(tests) == 1:
        return pair(tests[0], victim)
    return ProbeDecision(
        action=Tool.PROBE,
        args=PairArgs(recipe=ProbeRecipe.PAIR, victim_id=victim, ordered_ids=tuple(tests)),
        prediction=f"the victim fails after these {len(tests)} earlier tests",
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
        short_reason="the pair failed and restoring this handle the polluter writes rescued it",
    )
