"""Opaque handles issued for one job, and their resolution back to what the broker owns.

The model sees only the handles. Node IDs, source locations, state handles and receipt
references stay here, on the broker's side. A handle reaches only what this job's table
issued; one it never issued does not resolve, whatever its spelling.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

from orderwitness.models.base import StrictModel
from orderwitness.models.handle import StateHandle
from orderwitness.models.incident import NodeId
from orderwitness.tools.actions import (
    Decision,
    EvidenceDecision,
    ProbeDecision,
    ReadDecision,
    SubmitDecision,
)


class Span(StrictModel):
    """A line interval of one blob in the job's pinned source tree."""

    blob: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    path: str = Field(min_length=1)
    qualname: str = Field(min_length=1)
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)


class UnresolvedHandleError(LookupError):
    """A handle this job never issued."""

    code = "INVALID_REF"


class HandleTable:
    """The handles of one job, issued in a fixed order so a replayed job issues the same ones."""

    def __init__(self, job: str) -> None:
        self.job = job
        self._tests: list[str] = []
        self._test_ids: dict[str, int] = {}
        self._spans: dict[str, Span] = {}
        self._span_ids: dict[Span, str] = {}
        self._states: dict[str, StateHandle] = {}
        self._state_ids: dict[StateHandle, str] = {}
        self._events: dict[str, str] = {}
        self._event_ids: dict[str, str] = {}

    def test(self, nodeid: NodeId) -> int:
        """The handle of a collected test, issued on first use."""
        if nodeid not in self._test_ids:
            self._test_ids[nodeid] = len(self._tests)
            self._tests.append(nodeid)
        return self._test_ids[nodeid]

    def span(self, span: Span) -> str:
        if span not in self._span_ids:
            issued = f"S{len(self._spans) + 1}"
            self._spans[issued] = span
            self._span_ids[span] = issued
        return self._span_ids[span]

    def state(self, handle: StateHandle) -> str:
        if handle not in self._state_ids:
            issued = f"H{len(self._states) + 1}"
            self._states[issued] = handle
            self._state_ids[handle] = issued
        return self._state_ids[handle]

    def event(self, reference: str) -> str:
        """The handle of a stored receipt, such as a ledger attempt's dispatch key."""
        if reference not in self._event_ids:
            issued = f"E{len(self._events) + 1}"
            self._events[issued] = reference
            self._event_ids[reference] = issued
        return self._event_ids[reference]

    def issued_test(self, nodeid: str) -> int | None:
        """The handle already issued for ``nodeid``, without issuing one."""
        return self._test_ids.get(nodeid)

    def issued_state(self, handle: StateHandle) -> str | None:
        """The ID already issued for ``handle``, without issuing one."""
        return self._state_ids.get(handle)

    def issued_tests(self) -> tuple[int, ...]:
        return tuple(range(len(self._tests)))

    def issued_spans(self) -> tuple[str, ...]:
        return tuple(self._spans)

    def issued_states(self) -> tuple[str, ...]:
        return tuple(self._states)

    def issued_events(self) -> tuple[str, ...]:
        return tuple(self._events)

    def node(self, handle: int) -> str:
        if not 0 <= handle < len(self._tests):
            raise UnresolvedHandleError(f"test {handle} was not issued for this job")
        return self._tests[handle]

    def span_of(self, handle: str) -> Span:
        return _resolve(self._spans, handle, "span")

    def state_of(self, handle: str) -> StateHandle:
        return _resolve(self._states, handle, "state handle")

    def event_of(self, handle: str) -> str:
        return _resolve(self._events, handle, "receipt")

    def unresolved(self, decision: Decision) -> list[str]:
        """Every handle the decision names that this job never issued, in a stable order."""
        tests: list[int] = []
        spans: list[str] = []
        states: list[str] = []
        events: list[str] = list(decision.evidence_ids)
        if isinstance(decision, ProbeDecision):
            tests += [*decision.args.ordered_ids, decision.args.victim_id]
            states += [decision.args.handle] if decision.args.handle else []
        elif isinstance(decision, ReadDecision):
            spans.append(decision.args.span_id)
        elif isinstance(decision, EvidenceDecision):
            events += decision.args.event_ids
        elif isinstance(decision, SubmitDecision):
            tests += [decision.args.polluter, decision.args.victim]
            states += [decision.args.handle] if decision.args.handle else []
            spans += decision.args.span_ids
            events += decision.args.evidence_ids
        missing = [f"test {t}" for t in tests if not 0 <= t < len(self._tests)]
        missing += [f"span {s}" for s in spans if s not in self._spans]
        missing += [f"state handle {h}" for h in states if h not in self._states]
        missing += [f"receipt {e}" for e in events if e not in self._events]
        return list(dict.fromkeys(missing))


def _resolve[T](issued: dict[str, T], handle: str, kind: str) -> T:
    try:
        return issued[handle]
    except KeyError:
        raise UnresolvedHandleError(f"{kind} {handle} was not issued for this job") from None
