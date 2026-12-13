"""Handles are issued for one job and resolve only to what that job issued."""

import json
from typing import Any

import pytest

from orderwitness.models.handle import StateHandle
from orderwitness.tools.actions import DECISION
from orderwitness.tools.handles import HandleTable, Span, UnresolvedHandleError

WRITER = "test/test_prase_it.py::BaseTests::test_envvar_defined_false_upper_case"
VICTIM = "test/test_prase_it.py::BaseTests::test_envvar_defined_false"
SPAN = Span(
    blob="0" * 64,
    path="test/test_prase_it.py",
    qualname="BaseTests.test_envvar_defined_false_upper_case",
    start_line=770,
    end_line=776,
)


def table() -> HandleTable:
    handles = HandleTable("job-1")
    handles.test(WRITER)
    handles.test(VICTIM)
    handles.span(SPAN)
    handles.state(StateHandle(kind="env", name="TEST_ENV"))
    handles.event("r1/probe/0/abcd")
    return handles


def decision(action: str, args: dict[str, Any], **extra: Any) -> Any:
    return DECISION.validate_json(json.dumps({"action": action, "args": args, **extra}))


def test_handles_are_issued_once_in_order_and_resolve_back() -> None:
    handles = table()
    assert (handles.test(WRITER), handles.test(VICTIM)) == (0, 1)
    assert handles.node(1) == VICTIM
    assert handles.span(SPAN) == "S1"
    assert handles.span_of("S1") == SPAN
    assert handles.state(StateHandle(kind="env", name="TEST_ENV")) == "H1"
    assert handles.state_of("H1") == StateHandle(kind="env", name="TEST_ENV")
    assert handles.event("r1/probe/0/abcd") == "E1"
    assert handles.event_of("E1") == "r1/probe/0/abcd"


def test_two_jobs_that_learn_the_same_things_issue_the_same_handles() -> None:
    first, second = table(), table()
    assert [first.test(n) for n in (VICTIM, WRITER)] == [second.test(n) for n in (VICTIM, WRITER)]


@pytest.mark.parametrize(
    ("lookup", "handle"),
    [("node", 2), ("node", -1), ("span_of", "S2"), ("state_of", "H9"), ("event_of", "E0")],
)
def test_a_handle_never_issued_does_not_resolve(lookup: str, handle: Any) -> None:
    with pytest.raises(UnresolvedHandleError, match="not issued for this job") as refused:
        getattr(table(), lookup)(handle)
    assert refused.value.code == "INVALID_REF"


def test_another_jobs_handles_reach_nothing_here() -> None:
    other = HandleTable("job-2")
    for index in range(5):
        other.test(f"t.py::test_{index}")
    probe = decision("probe", {"ordered_ids": [3], "victim_id": 4, "recipe": "pair"})
    assert other.unresolved(probe) == []
    assert table().unresolved(probe) == ["test 3", "test 4"]


def test_every_handle_in_a_decision_is_checked() -> None:
    submit = decision(
        "submit",
        {
            "polluter": 0,
            "victim": 7,
            "handle": "H2",
            "span_ids": ["S1", "S5"],
            "evidence_ids": ["E1", "E3"],
            "claim_level": "mechanism",
        },
        evidence_ids=["E9"],
    )
    assert table().unresolved(submit) == [
        "test 7",
        "span S5",
        "state handle H2",
        "receipt E9",
        "receipt E3",
    ]


@pytest.mark.parametrize(
    ("action", "args"),
    [
        ("probe", {"ordered_ids": [0], "victim_id": 1, "recipe": "restore", "handle": "H1"}),
        ("read", {"span_id": "S1", "offset": 0, "lines": 10}),
        ("evidence", {"event_ids": ["E1"], "fields": ["outcome"]}),
        ("locate", {"query": "TEST_ENV", "kind": "writer", "limit": 3}),
        ("stop", {"reason": "budget"}),
    ],
)
def test_decisions_naming_only_issued_handles_resolve(action: str, args: dict[str, Any]) -> None:
    assert table().unresolved(decision(action, args)) == []


def test_looking_up_an_issued_handle_never_issues_one() -> None:
    handles = HandleTable("job-1")
    state = StateHandle(kind="env", name="OW_STATE")
    assert handles.issued_test("t.py::test_a") is None
    assert handles.issued_state(state) is None
    assert handles.test("t.py::test_a") == 0
    assert handles.issued_test("t.py::test_a") == 0
    assert handles.state(state) == "H1"
    assert handles.issued_state(state) == "H1"
    assert handles.issued_test("t.py::test_b") is None
    assert handles.test("t.py::test_b") == 1
