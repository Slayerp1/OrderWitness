"""Submission: the one-way step that freezes a claim, accepted only on the job's own receipts.

A claim is admitted only if the receipts it cites show it in this job: an order witness needs
a pair probe of exactly the polluter and then the victim, with nothing restored, in which the
victim failed with the target failure. A mechanism also needs a restore probe of the claimed
handle on that same pair, in which the handle was found changed and restored and the victim
passed. Nothing the decision says about itself counts, and a claim no probe tested cannot be
frozen. The independent verifier still repeats every claim with its own controls.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Literal

from orderwitness.ledger.records import canonical_json
from orderwitness.models.base import StrictModel
from orderwitness.models.enums import ProbeResult
from orderwitness.models.handle import StateHandle
from orderwitness.models.incident import NodeId
from orderwitness.tools.actions import ClaimLevel, Decision, SubmitDecision, TestHandle
from orderwitness.tools.handles import HandleTable
from orderwitness.tools.observe import Observed
from orderwitness.tools.registry import ToolFailureError


class Submission(StrictModel):
    """A frozen claim and the receipts it rests on, as dispatch keys in the job's ledger."""

    schema_version: Literal[1]
    run_id: str
    claim_level: ClaimLevel
    polluter: NodeId
    victim: NodeId
    handle: StateHandle | None = None
    witness: str
    """The pair probe's receipt."""
    rescue: str | None = None
    """The restore probe's receipt, for a mechanism claim."""

    def digest(self) -> str:
        return hashlib.sha256(canonical_json(self.model_dump(mode="json")).encode()).hexdigest()


class SubmissionDesk:
    """Checks a job's submit decisions against its probes, and freezes the first it accepts."""

    def __init__(self, run_id: str, victim: TestHandle, observed: Mapping[str, Observed]) -> None:
        self.run_id = run_id
        self.victim = victim
        self.observed = observed
        """The broker's observations, by receipt handle."""
        self.accepted: Submission | None = None

    def submit(self, decision: Decision, handles: HandleTable) -> str:
        """The registry's handler for submit: freeze the claim, or say what it lacks."""
        if not isinstance(decision, SubmitDecision):
            raise TypeError(f"the submit handler was given a {decision.action} decision")
        if self.accepted is not None:
            raise ToolFailureError("CLOSED", "a claim was already submitted for this job")
        self.accepted = self.check(decision, handles)
        return "accepted"

    def check(self, decision: SubmitDecision, handles: HandleTable) -> Submission:
        args = decision.args
        if args.victim != self.victim:
            raise ToolFailureError("MISSING_EVIDENCE", f"test {args.victim} is not the victim")
        pair = (args.polluter, args.victim)
        cited: dict[str, Observed] = {}
        for event in args.evidence_ids:
            observed = self.observed.get(event)
            if observed is None:
                raise ToolFailureError("MISSING_EVIDENCE", f"receipt {event} is not a probe")
            cited[event] = observed
        witness = next(
            (
                event
                for event, seen in cited.items()
                if seen.outcome is ProbeResult.TARGET_FAIL
                and seen.actual_order == pair
                and seen.unexpected_nodes == 0
                and seen.restored is None
            ),
            None,
        )
        if witness is None:
            raise ToolFailureError(
                "MISSING_EVIDENCE",
                f"no cited receipt shows test {args.polluter} and then the victim failing"
                " with the target failure",
            )
        rescue = None
        if args.claim_level is ClaimLevel.MECHANISM:
            rescue = next(
                (
                    event
                    for event, seen in cited.items()
                    if seen.outcome is ProbeResult.PASS
                    and seen.actual_order == pair
                    and seen.unexpected_nodes == 0
                    and seen.restored == args.handle
                    and seen.restore_changed is True
                ),
                None,
            )
            if rescue is None:
                raise ToolFailureError(
                    "MISSING_EVIDENCE",
                    f"no cited receipt shows a restore of {args.handle} on that pair"
                    " rescuing the victim",
                )
        return Submission(
            schema_version=1,
            run_id=self.run_id,
            claim_level=args.claim_level,
            polluter=handles.node(args.polluter),
            victim=handles.node(args.victim),
            handle=None if args.handle is None else handles.state_of(args.handle),
            witness=handles.event_of(witness),
            rescue=None if rescue is None else handles.event_of(rescue),
        )
