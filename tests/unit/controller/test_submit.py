"""A claim is frozen only when the receipts it cites show it, and only once."""

import json
from typing import Any

import pytest

from orderwitness.controller.submit import SubmissionDesk
from orderwitness.models.enums import Phase, ProbeResult
from orderwitness.models.handle import StateHandle
from orderwitness.tools.actions import Tool
from orderwitness.tools.handles import HandleTable
from orderwitness.tools.observe import Observed
from orderwitness.tools.registry import Registry, ToolResult

ORDER = ["t.py::test_a", "t.py::test_b", "t.py::test_polluter", "t.py::test_c", "t.py::test_victim"]
STATE = StateHandle(kind="env", name="OW_STATE")
OTHER = StateHandle(kind="env", name="OW_OTHER")


def seen(event: str, outcome: ProbeResult, order: tuple[int, ...], **extra: Any) -> Observed:
    failed = outcome is ProbeResult.TARGET_FAIL
    return Observed(
        event=event,
        outcome=outcome,
        actual_order=order,
        failure_phase=Phase.CALL if failed else None,
        exception_type="builtins.AssertionError" if failed else None,
        duration_ms=10,
        **extra,
    )


OBSERVED = {
    "E1": seen("E1", ProbeResult.TARGET_FAIL, (2, 4)),
    "E2": seen("E2", ProbeResult.PASS, (2, 4), restored="H1", restore_changed=True),
    "E3": seen("E3", ProbeResult.TARGET_FAIL, (1, 2, 4)),
    "E4": seen("E4", ProbeResult.PASS, (2, 4), restored="H1", restore_changed=False),
    "E5": seen("E5", ProbeResult.PASS, (2, 4), restored="H2", restore_changed=True),
    "E6": seen("E6", ProbeResult.PASS, (2, 4)),
    "E7": seen("E7", ProbeResult.TARGET_FAIL, (2, 4), unexpected_nodes=1),
}


def handles() -> HandleTable:
    table = HandleTable("job-1")
    for nodeid in ORDER:
        table.test(nodeid)
    table.state(STATE)
    table.state(OTHER)
    for index in range(1, 9):
        table.event(f"run-1/probe/{index}")
    return table


def submit(desk: SubmissionDesk, level: str, evidence: list[str], **args: Any) -> ToolResult:
    registry = Registry()
    registry.register(Tool.SUBMIT, desk.submit)
    decision = {
        "action": "submit",
        "args": {
            "claim_level": level,
            "polluter": 2,
            "victim": 4,
            "span_ids": [],
            "evidence_ids": evidence,
            **args,
        },
    }
    return registry.handle(json.dumps(decision), handles())


def desk() -> SubmissionDesk:
    return SubmissionDesk("run-1", 4, OBSERVED)


def test_an_order_witness_rests_on_a_cited_failing_pair() -> None:
    accepting = desk()
    result = submit(accepting, "order_witness", ["E6", "E1"])
    assert (result.ok, result.output) == (True, "accepted")
    accepted = accepting.accepted
    assert accepted is not None
    assert (accepted.polluter, accepted.victim) == ("t.py::test_polluter", "t.py::test_victim")
    assert (accepted.handle, accepted.witness, accepted.rescue) == (None, "run-1/probe/1", None)


def test_a_mechanism_also_rests_on_a_cited_rescue_of_its_handle() -> None:
    accepting = desk()
    result = submit(accepting, "mechanism", ["E1", "E2"], handle="H1")
    assert result.ok, result.message
    accepted = accepting.accepted
    assert accepted is not None
    assert (accepted.handle, accepted.rescue) == (STATE, "run-1/probe/2")
    assert len(accepted.digest()) == 64


@pytest.mark.parametrize(
    ("level", "evidence", "extra", "says"),
    [
        ("order_witness", ["E6"], {}, "no cited receipt shows test 2 and then the victim"),
        ("order_witness", ["E3"], {}, "no cited receipt shows test 2"),
        ("order_witness", ["E7"], {}, "no cited receipt shows test 2"),
        ("order_witness", ["E2"], {}, "no cited receipt shows test 2"),
        ("mechanism", ["E1"], {"handle": "H1"}, "no cited receipt shows a restore of H1"),
        ("mechanism", ["E1", "E4"], {"handle": "H1"}, "no cited receipt shows a restore of H1"),
        ("mechanism", ["E1", "E5"], {"handle": "H1"}, "no cited receipt shows a restore of H1"),
        ("order_witness", ["E8"], {}, "receipt E8 is not a probe"),
        ("order_witness", ["E1"], {"victim": 3}, "test 3 is not the victim"),
    ],
    ids=[
        "pair-passed",
        "longer-order",
        "unissued-test-ran",
        "pair-was-restored",
        "no-rescue-cited",
        "handle-unchanged",
        "other-handle",
        "not-a-probe",
        "other-victim",
    ],
)
def test_a_claim_its_receipts_do_not_show_is_refused(
    level: str, evidence: list[str], extra: dict[str, Any], says: str
) -> None:
    refusing = desk()
    result = submit(refusing, level, evidence, **extra)
    assert (result.dispatched, result.code) == (True, "MISSING_EVIDENCE")
    assert says in result.message
    assert refusing.accepted is None


def test_a_job_freezes_one_claim() -> None:
    accepting = desk()
    assert submit(accepting, "order_witness", ["E1"]).ok
    first = accepting.accepted
    again = submit(accepting, "mechanism", ["E1", "E2"], handle="H1")
    assert again.code == "CLOSED"
    assert accepting.accepted == first
