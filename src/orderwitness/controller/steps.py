"""One investigation's transcript: every decision, who made it, and what it observed.

The transcript is rebuilt from the ledger's receipts on every pass, so a resumed job holds
the same steps as the run that was interrupted, and shows the model the same prompt.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from orderwitness.ledger.records import canonical_json
from orderwitness.tools.actions import Decision, Tool
from orderwitness.tools.observe import Observed
from orderwitness.tools.registry import ToolResult

OUTAGE = "OUTAGE"
"""The code of a step whose decision the model never answered, even after retries."""


class Actor(StrEnum):
    POLICY = "policy"
    """The controller's fixed fast path, which runs before any model call."""
    MODEL = "model"


@dataclass(frozen=True)
class Step:
    number: int
    """Counted from 1 across the whole job."""
    actor: Actor
    decision: Decision | None
    """The typed decision; None when a reply was refused before it could be typed."""
    result: ToolResult
    repeat_of: int | None = None
    """The earlier step whose observation this one shows again, without running anything."""
    observed: Observed | None = None
    """What the probe this step ran (or repeated) recorded, failed probes included."""

    @property
    def replayed(self) -> bool:
        """Whether this step ran a probe, and so used one replay."""
        return self.result.tool is Tool.PROBE and self.result.dispatched and self.repeat_of is None

    @property
    def progressed(self) -> bool:
        """Whether this step added an observation the job did not have.

        A refusal, a repeat and a refused submission add nothing. A probe that hit a typed
        failure still ran, and what it hit is new.
        """
        if self.repeat_of is not None or not self.result.dispatched:
            return False
        return not (self.result.tool is Tool.SUBMIT and not self.result.ok)


def action_key(decision: Decision) -> str:
    """What a decision asks for, without its prediction or reasons: equal keys run the same."""
    return canonical_json(decision.model_dump(mode="json", include={"action", "args"}))
