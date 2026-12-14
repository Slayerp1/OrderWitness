"""The rules that end an investigation, whoever is deciding (blueprint §16).

- **References.** The job starts by checking that the victim passes alone and fails after the
  captured order. A reference that disagrees is run once more; two disagreements end the
  diagnosis as not reproducible.
- **No progress.** A step that adds no observation (a refusal, a repeat that was answered
  from an earlier step, a refused submission, an outage) advances a counter; any step that
  adds one resets it. Two in a row end the search with a partial report.
- **The best pair.** However the search ends, a witnessed pair, the polluter then the victim
  failing with the target failure, is kept and frozen as an order witness. An untested
  state explanation is never promoted.
"""

from __future__ import annotations

from collections.abc import Sequence

from orderwitness.controller.steps import Step
from orderwitness.models.enums import ProbeResult
from orderwitness.tools.actions import ProbeDecision, RestoreArgs

INCONSISTENT_LIMIT = 2
NO_PROGRESS_LIMIT = 2


def holds(step: Step, expected: ProbeResult) -> bool:
    """Whether a probe step ran cleanly and showed the expected outcome."""
    return step.result.ok and step.observed is not None and step.observed.outcome is expected


class NoProgress:
    """Counts consecutive steps that added nothing."""

    def __init__(self, limit: int = NO_PROGRESS_LIMIT) -> None:
        if limit < 1:
            raise ValueError("the limit must be positive")
        self.limit = limit
        self.run = 0

    def record(self, step: Step) -> bool:
        """Count ``step``; True when it makes ``limit`` steps in a row without progress."""
        self.run = 0 if step.progressed else self.run + 1
        return self.run >= self.limit


def witnessed_pair(
    steps: Sequence[Step], victim: int, polluter: int | None = None
) -> tuple[int, str] | None:
    """The first pair probe of one earlier test and the victim that failed as the target did.

    Returns the polluter's handle and the probe's receipt handle; with ``polluter``, only a
    pair of that test counts.
    """
    for step in steps:
        seen = step.observed
        if (
            step.result.ok
            and seen is not None
            and seen.outcome is ProbeResult.TARGET_FAIL
            and len(seen.actual_order) == 2
            and seen.actual_order[1] == victim
            and polluter in (None, seen.actual_order[0])
            and seen.unexpected_nodes == 0
            and seen.restored is None
        ):
            return seen.actual_order[0], seen.event
    return None


def restored(steps: Sequence[Step], polluter: int) -> dict[str, Step]:
    """The restores already run after ``polluter`` alone, by state handle, each at its first step.

    A restore counts once it was dispatched, whatever came back: asking for it again would
    only show the same receipt.
    """
    tried: dict[str, Step] = {}
    for step in steps:
        decision = step.decision
        if (
            isinstance(decision, ProbeDecision)
            and isinstance(decision.args, RestoreArgs)
            and decision.args.ordered_ids == (polluter,)
            and step.result.dispatched
        ):
            tried.setdefault(decision.args.handle, step)
    return tried
