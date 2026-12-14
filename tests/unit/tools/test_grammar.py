"""A job's schema admits only the handles issued to it, and only removes choices."""

import json
import re
from typing import Any

import pytest

from orderwitness.models.handle import StateHandle
from orderwitness.tools.actions import ProbeRecipe, Tool, decision_schema
from orderwitness.tools.grammar import EXPLANATIONS, NARROWED, job_schema
from orderwitness.tools.handles import HandleTable, Span
from orderwitness.tools.registry import Registry, ToolResult

HANDLE_PATTERN = re.compile(r"^\^[SHE]\[")
VICTIM = 4


def names_a_handle(field: dict[str, Any]) -> bool:
    shape = field.get("items", field)
    if shape.get("type") == "integer" and shape.get("maximum") == 99_999:
        return True
    pattern = shape.get("pattern") or next(
        (option.get("pattern") for option in shape.get("anyOf", ()) if "pattern" in option), None
    )
    return bool(pattern and HANDLE_PATTERN.match(pattern))


def job(*, states: int = 2, spans: int = 1, events: int = 2, tests: int = 5) -> HandleTable:
    handles = HandleTable("job-1")
    for index in range(tests):
        handles.test(f"tests/test_x.py::test_{index}")
    for index in range(states):
        handles.state(StateHandle(kind="env", name=f"OW_GRAMMAR_{index}"))
    for index in range(spans):
        handles.span(
            Span(blob="0" * 64, path="t.py", qualname=f"f{index}", start_line=1, end_line=9)
        )
    for index in range(events):
        handles.event(f"run/probe/{index}")
    return handles


def actions(schema: dict[str, Any]) -> set[str]:
    return set(schema["discriminator"]["mapping"])


def recipes(schema: dict[str, Any]) -> set[str]:
    return set(schema["$defs"]["ProbeDecision"]["properties"]["args"]["discriminator"]["mapping"])


def test_every_field_that_names_a_handle_is_narrowed() -> None:
    general = decision_schema()["$defs"]
    found = {
        (name, field)
        for name, definition in general.items()
        for field, shape in definition.get("properties", {}).items()
        if names_a_handle(shape)
    }
    assert found == {(name, field) for name, fields in NARROWED.items() for field in fields}


def test_a_full_job_offers_every_action_naming_only_its_own_handles() -> None:
    schema = job_schema(job(), VICTIM)
    defs = schema["$defs"]
    assert actions(schema) == {"locate", "read", "probe", "evidence", "submit", "stop"}
    assert defs["PairArgs"]["properties"]["victim_id"]["const"] == VICTIM
    order = defs["RestoreArgs"]["properties"]["ordered_ids"]
    assert (order["items"]["enum"], order["minItems"], order["maxItems"]) == ([0, 1, 2, 3], 1, 4)
    assert defs["RestoreArgs"]["properties"]["handle"]["enum"] == ["H1", "H2"]
    assert defs["MechanismClaim"]["properties"]["polluter"]["enum"] == [0, 1, 2, 3]
    assert defs["MechanismClaim"]["properties"]["victim"]["const"] == VICTIM
    assert defs["ReadArgs"]["properties"]["span_id"]["enum"] == ["S1"]
    assert defs["EvidenceArgs"]["properties"]["event_ids"]["items"]["enum"] == ["E1", "E2"]
    assert defs["EvidenceArgs"]["properties"]["event_ids"]["maxItems"] == 2


def test_an_action_needing_a_handle_the_job_lacks_is_not_offered() -> None:
    schema = job_schema(job(states=0, spans=0, events=0), VICTIM)
    assert actions(schema) == {"locate", "probe", "stop"}
    assert recipes(schema) == {"alone", "pair"}
    assert {"RestoreArgs", "ReadDecision", "SubmitDecision", "MechanismClaim"}.isdisjoint(
        schema["$defs"]
    )
    evidence = schema["$defs"]["ProbeDecision"]["properties"]["evidence_ids"]
    assert evidence["maxItems"] == 0
    assert "items" not in evidence


def test_a_job_with_only_its_victim_can_run_it_alone_and_nothing_else() -> None:
    schema = job_schema(job(tests=1, states=1, events=1), 0)
    assert recipes(schema) == {"alone"}
    assert actions(schema) == {"locate", "read", "probe", "evidence", "stop"}


def test_a_job_is_offered_only_the_actions_it_can_run() -> None:
    schema = job_schema(job(), VICTIM, {Tool.PROBE, Tool.EVIDENCE, Tool.SUBMIT})
    assert actions(schema) == {"probe", "evidence", "submit", "stop"}
    assert {"LocateDecision", "LocateArgs", "LocateKind", "ReadArgs"}.isdisjoint(schema["$defs"])


def test_stop_is_always_offered() -> None:
    assert actions(job_schema(job(), VICTIM, ())) == {"stop"}


def references(node: Any) -> set[str]:
    if isinstance(node, dict):
        found = {node["$ref"].rsplit("/", 1)[-1]} if "$ref" in node else set()
        return found.union(*(references(value) for value in node.values()))
    if isinstance(node, list):
        return set().union(*(references(value) for value in node))
    return set()


@pytest.mark.parametrize(
    "schema",
    [
        job_schema(job(), VICTIM),
        job_schema(job(states=0, spans=0, events=0), VICTIM),
        job_schema(job(), VICTIM, {Tool.PROBE}),
        job_schema(
            job(states=3), VICTIM, recipes={ProbeRecipe.RESTORE}, polluter=2, explained=True
        ),
        job_schema(job(states=3), VICTIM, recipes={ProbeRecipe.RESTORE}, restorable=set()),
    ],
    ids=["full", "bare", "probe-only", "stage", "stage-tried"],
)
def test_no_definition_is_left_that_nothing_refers_to(schema: dict[str, Any]) -> None:
    assert set(schema["$defs"]) == references(schema)


def test_a_victim_the_job_never_issued_is_refused() -> None:
    with pytest.raises(ValueError, match="not issued"):
        job_schema(job(tests=3), VICTIM)


def test_narrowing_leaves_the_general_schema_untouched() -> None:
    before = json.dumps(decision_schema(), sort_keys=True)
    job_schema(job(states=0), VICTIM)
    assert json.dumps(decision_schema(), sort_keys=True) == before


def test_every_narrowed_choice_is_one_the_general_schema_and_the_registry_accept() -> None:
    handles = job()
    defs = job_schema(handles, VICTIM)["$defs"]
    general = decision_schema()["$defs"]
    for name, fields in NARROWED.items():
        for field in fields:
            narrowed = defs[name]["properties"][field]
            original = general[name]["properties"][field]
            shape = original.get("items", original)
            pattern = shape.get("pattern") or next(
                (o["pattern"] for o in shape.get("anyOf", ()) if "pattern" in o), None
            )
            for value in narrowed.get("items", narrowed).get("enum", ()):
                if pattern:
                    assert re.match(pattern, value)
                else:
                    assert 0 <= value <= shape["maximum"]
    decisions = [
        {
            "action": "probe",
            "args": {"recipe": "restore", "victim_id": 4, "ordered_ids": [3, 0], "handle": "H2"},
        },
        {
            "action": "read",
            "args": {"span_id": "S1", "offset": 0, "lines": 5},
            "evidence_ids": ["E1"],
        },
        {"action": "evidence", "args": {"event_ids": ["E2", "E1"], "fields": ["outcome"]}},
        {
            "action": "submit",
            "args": {
                "claim_level": "mechanism",
                "polluter": 3,
                "victim": 4,
                "span_ids": ["S1"],
                "evidence_ids": ["E1"],
                "handle": "H1",
            },
        },
    ]
    for decision in decisions:
        judged = Registry().validate(json.dumps(decision), handles)
        assert not isinstance(judged, ToolResult), judged
        assert judged.action == decision["action"]


def stage(**narrowing: Any) -> dict[str, Any]:
    """The schema of a job that witnessed test 2 polluting, with three handles issued."""
    return job_schema(
        job(states=3),
        VICTIM,
        {Tool.PROBE, Tool.EVIDENCE, Tool.SUBMIT},
        recipes={ProbeRecipe.RESTORE},
        polluter=2,
        **narrowing,
    )


def test_a_stage_holds_probes_to_restores_of_the_witnessed_pair_on_untried_handles() -> None:
    schema = stage(restorable={"H1", "H3"})
    defs = schema["$defs"]
    assert actions(schema) == {"probe", "evidence", "submit", "stop"}
    assert recipes(schema) == {"restore"}
    order = defs["RestoreArgs"]["properties"]["ordered_ids"]
    assert (order["items"]["enum"], order["minItems"], order["maxItems"]) == ([2], 1, 1)
    assert defs["RestoreArgs"]["properties"]["handle"]["enum"] == ["H1", "H3"]
    assert defs["MechanismClaim"]["properties"]["handle"]["enum"] == ["H1", "H2", "H3"]
    for claim in ("MechanismClaim", "WitnessClaim"):
        assert defs[claim]["properties"]["polluter"]["enum"] == [2]


def test_with_every_handle_tried_a_stage_can_only_claim_read_or_stop() -> None:
    schema = stage(restorable=set())
    assert actions(schema) == {"evidence", "submit", "stop"}
    assert "RestoreArgs" not in schema["$defs"]


def test_an_explained_decision_states_its_prediction_or_reason_after_its_action() -> None:
    defs = stage(explained=True)["$defs"]
    for name, field in EXPLANATIONS.items():
        properties = defs[name]["properties"]
        assert list(properties)[:3] == ["action", "args", field]
        assert properties[field]["minLength"] == 1
        assert "default" not in properties[field]
        assert set(defs[name]["required"]) == {"action", "args", field}
    general = decision_schema()["$defs"]
    assert "prediction" not in general["ProbeDecision"]["required"]
    assert "default" in general["ProbeDecision"]["properties"]["prediction"]


def test_a_stage_refuses_a_polluter_or_handle_the_job_never_issued() -> None:
    with pytest.raises(ValueError, match="earlier test"):
        job_schema(job(), VICTIM, polluter=VICTIM)
    with pytest.raises(ValueError, match="restorable"):
        stage(restorable={"H9"})
