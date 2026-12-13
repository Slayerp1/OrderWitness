"""The handlers behind the registry: the only code that turns a valid decision into an effect.

A handler resolves the decision's handles through the job's table, so nothing a model wrote
reaches execution: the broker owns the node IDs, the project and the interventions. Every
replay goes through the metered runner, so it is paid for before it starts and its receipt
is kept, and the model is shown only the observation.
"""

from __future__ import annotations

from pathlib import Path

from orderwitness.ledger.metered import MeteredRunner
from orderwitness.models.signature import FailureSignature
from orderwitness.probe.classify import InvalidReason
from orderwitness.sandbox.container import ContainerRunnerError
from orderwitness.sandbox.intervention import Intervention
from orderwitness.tools.actions import Decision, ProbeDecision, Tool
from orderwitness.tools.handles import HandleTable
from orderwitness.tools.observe import observe, render, to_text
from orderwitness.tools.registry import Registry, ToolFailureError

DRIFTED = frozenset(
    {InvalidReason.DRIFT, InvalidReason.ORDER_MISMATCH, InvalidReason.COLLECTION_ERROR}
)
BROKEN = frozenset({InvalidReason.STREAM_ERROR, InvalidReason.INCOMPLETE})


class Broker:
    """Runs the probes a job's decisions ask for, against one project and target failure."""

    def __init__(self, runner: MeteredRunner, project: Path, target: FailureSignature) -> None:
        self.runner = runner
        self.project = project
        self.target = target

    def register(self, registry: Registry) -> None:
        registry.register(Tool.PROBE, self.probe)

    def probe(self, decision: Decision, handles: HandleTable) -> str:
        """Replay the named tests, then the victim, in a fresh guest, restoring one handle if asked.

        A replay that ran but cannot count as evidence still cost an execution; its receipt
        is named in the failure so a later decision can look at it again.
        """
        if not isinstance(decision, ProbeDecision):
            raise TypeError(f"the probe handler was given a {decision.action} decision")
        args = decision.args
        victim = handles.node(args.victim_id)
        order = (*(handles.node(test) for test in args.ordered_ids), victim)
        restore = (
            None
            if args.handle is None
            else Intervention("restore", handles.state_of(args.handle), victim)
        )
        try:
            receipt = self.runner.run(self.project, order, restore)
        except (ContainerRunnerError, OSError) as error:
            raise ToolFailureError("SETUP", "the guest could not be started") from error
        if self.runner.last_key is None:
            raise RuntimeError("the metered runner answered without a dispatch key")
        event = handles.event(self.runner.last_key)
        observed = observe(receipt, event=event, target=self.target, handles=handles)
        if receipt.timed_out:
            raise ToolFailureError("TIMEOUT", f"the replay hit its time limit (receipt {event})")
        if observed.invalid_reason in DRIFTED:
            raise ToolFailureError(
                "DRIFT", f"the tests that ran were not the tests asked for (receipt {event})"
            )
        if observed.invalid_reason in BROKEN:
            raise ToolFailureError("SETUP", f"the guest did not finish cleanly (receipt {event})")
        if restore is not None and observed.restore_changed is None:
            raise ToolFailureError(
                "UNSUPPORTED",
                f"the restore could not be applied to {args.handle} (receipt {event})",
            )
        return to_text(render(observed))
