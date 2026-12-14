"""Search a captured order for the test that breaks the victim.

The search spends single exploratory replays, one fresh process each:

1. The captured order must fail with the target; otherwise the incident is
   not reproducible here and the search stops.
2. The victim must pass alone; otherwise the failure is not order-dependent.
3. The predecessors are narrowed with order-preserving delta debugging until
   the remaining prefix is 1-minimal, within one total budget.

A single remaining test is a polluter candidate; several are an interaction.
Search probes are exploration, not evidence: confirm a candidate with the
three-trial order-witness check before reporting it.

With a ranking, step 3 first tests hypotheses: the predecessors at or above
each score tier, in captured order. The first that reproduces becomes the
search space; if none does, the whole prefix is narrowed as before. Every
hypothesis costs one replay from the same budget and is recorded, held or not.
"""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path

from pydantic import Field

from orderwitness.context.rank import MAX_SCORE, RankedTest
from orderwitness.models.base import StrictModel
from orderwitness.models.enums import ProbeResult
from orderwitness.models.signature import FailureSignature
from orderwitness.probe.classify import Observation, classify
from orderwitness.probe.narrow import narrow
from orderwitness.probe.witness import Runner

DEFAULT_BUDGET = 24
"""Search executions per incident, including the two opening probes."""


class SearchStatus(StrEnum):
    POLLUTER_FOUND = "polluter_found"
    INTERACTION = "interaction"
    BUDGET_EXHAUSTED = "budget_exhausted"
    NOT_REPRODUCIBLE = "not_reproducible"
    VICTIM_FAILS_ALONE = "victim_fails_alone"


class Strategy(StrEnum):
    DDMIN = "ddmin"
    """Order-preserving delta debugging over the whole prefix."""
    RANKED = "ranked"
    """Test ranked suspect sets first, then narrow the first that reproduces."""


class Hypothesis(StrictModel):
    """One ranked guess, tested with one replay: these suspects, in order, break the victim."""

    threshold: int = Field(ge=1, le=MAX_SCORE)
    suspects: tuple[str, ...]
    probe: int
    held: bool


class Probe(StrictModel):
    """One exploratory replay and how the victim fared in it."""

    index: int
    order: tuple[str, ...]
    observation: Observation
    wall_ms: int
    image: str | None = None
    reused: bool = False
    """Answered from a receipt the ledger committed earlier: exploration, never repetition."""


class SearchReport(StrictModel):
    """Every probe of one polluter search, and the 1-minimal prefix it reached."""

    victim: str
    target: FailureSignature
    captured: tuple[str, ...]
    budget: int = Field(ge=2)
    status: SearchStatus
    minimal: tuple[str, ...]
    probes: tuple[Probe, ...]
    strategy: Strategy = Strategy.DDMIN
    ranking: tuple[RankedTest, ...] = ()
    hypotheses: tuple[Hypothesis, ...] = ()

    @property
    def polluter(self) -> str | None:
        return self.minimal[0] if self.status is SearchStatus.POLLUTER_FOUND else None


def search_polluter(
    runner: Runner,
    project: Path,
    order: Sequence[str],
    target: FailureSignature,
    *,
    budget: int = DEFAULT_BUDGET,
    ranking: Sequence[RankedTest] | None = None,
) -> SearchReport:
    """Narrow ``order``, whose last node is the victim, to a 1-minimal failing prefix.

    Passing a ranking of the predecessors selects the ranked strategy.
    """
    captured = tuple(order)
    if len(captured) < 2:
        raise ValueError("the captured order needs at least one predecessor and the victim")
    if budget < 2:
        raise ValueError("budget must cover the captured order and the victim alone")
    victim, predecessors = captured[-1], captured[:-1]
    probes: list[Probe] = []
    hypotheses: list[Hypothesis] = []

    def replay(candidate: tuple[str, ...]) -> ProbeResult:
        receipt = runner.run(project, candidate)
        observation = classify(receipt, victim, target, require_clean_predecessors=False)
        probes.append(
            Probe(
                index=len(probes),
                order=candidate,
                observation=observation,
                wall_ms=receipt.wall_ms,
                image=receipt.image,
            )
        )
        return observation.result

    def report(status: SearchStatus, minimal: tuple[str, ...]) -> SearchReport:
        return SearchReport(
            victim=victim,
            target=target,
            captured=captured,
            budget=budget,
            status=status,
            minimal=minimal,
            probes=tuple(probes),
            strategy=Strategy.DDMIN if ranking is None else Strategy.RANKED,
            ranking=tuple(ranking or ()),
            hypotheses=tuple(hypotheses),
        )

    if replay(captured) is not ProbeResult.TARGET_FAIL:
        return report(SearchStatus.NOT_REPRODUCIBLE, ())
    if replay((victim,)) is not ProbeResult.PASS:
        return report(SearchStatus.VICTIM_FAILS_ALONE, ())

    known: dict[tuple[str, ...], bool] = {}
    space = predecessors
    for threshold, suspects in suspect_sets(predecessors, ranking or ()):
        if len(probes) >= budget:
            return report(SearchStatus.BUDGET_EXHAUSTED, space)
        held = replay((*suspects, victim)) is ProbeResult.TARGET_FAIL
        known[suspects] = held
        hypotheses.append(
            Hypothesis(threshold=threshold, suspects=suspects, probe=len(probes) - 1, held=held)
        )
        if held:
            space = suspects
            break
    narrowing = narrow(
        space,
        lambda subset: replay((*subset, victim)) is ProbeResult.TARGET_FAIL,
        budget=budget - len(probes),
        known=known,
    )
    if narrowing.exhausted:
        status = SearchStatus.BUDGET_EXHAUSTED
    elif len(narrowing.minimal) == 1:
        status = SearchStatus.POLLUTER_FOUND
    else:
        status = SearchStatus.INTERACTION
    return report(status, narrowing.minimal)


def suspect_sets(
    predecessors: tuple[str, ...], ranking: Sequence[RankedTest]
) -> list[tuple[int, tuple[str, ...]]]:
    """Distinct suspect sets, strongest tier first, each smaller than the whole prefix.

    Each set is every predecessor scoring at least its threshold, in captured order: the
    hypotheses a ranked search tests before it narrows.
    """
    scores = {ranked.nodeid: ranked.score for ranked in ranking}
    sets: list[tuple[int, tuple[str, ...]]] = []
    for threshold in range(MAX_SCORE, 0, -1):
        suspects = tuple(p for p in predecessors if scores.get(p, 0) >= threshold)
        if suspects and suspects != predecessors and all(suspects != s for _, s in sets):
            sets.append((threshold, suspects))
    return sets
