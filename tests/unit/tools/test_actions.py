"""A decision says one thing, in one shape, naming only opaque handles."""

import json
from typing import Any

import pytest
from pydantic import ValidationError

from orderwitness.tools.actions import (
    DECISION,
    MAX_ORDER,
    ClaimLevel,
    ProbeDecision,
    ProbeRecipe,
    SubmitDecision,
    Tool,
    decision_schema,
)

VALID: dict[str, dict[str, Any]] = {
    "locate": {"query": "TEST_ENV", "kind": "writer", "limit": 5},
    "read": {"span_id": "S18", "offset": 0, "lines": 8},
    "probe": {"ordered_ids": [4], "victim_id": 9, "recipe": "pair"},
    "evidence": {"event_ids": ["E4", "E7"], "fields": ["outcome", "phase"]},
    "submit": {
        "polluter": 4,
        "victim": 9,
        "handle": "H2",
        "span_ids": ["S18", "S21"],
        "evidence_ids": ["E4", "E7"],
        "claim_level": "mechanism",
    },
    "stop": {"reason": "inseparable"},
}


def parse(action: str, args: dict[str, Any], **extra: Any) -> Any:
    return DECISION.validate_json(json.dumps({"action": action, "args": args, **extra}))


def with_args(action: str, **changes: Any) -> dict[str, Any]:
    return {**VALID[action], **changes}


@pytest.mark.parametrize("action", sorted(VALID))
def test_every_action_has_one_valid_shape(action: str) -> None:
    decision = parse(action, VALID[action], prediction="target_fail", short_reason="writer")
    assert decision.action == Tool(action)


def test_the_blueprint_example_trace_parses() -> None:
    restore = {"ordered_ids": [4], "victim_id": 9, "recipe": "restore", "handle": "H2"}
    probe = parse("probe", restore)
    assert isinstance(probe, ProbeDecision)
    assert probe.args.recipe is ProbeRecipe.RESTORE
    submit = parse("submit", VALID["submit"], evidence_ids=["E4", "E7"])
    assert isinstance(submit, SubmitDecision)
    assert submit.args.claim_level is ClaimLevel.MECHANISM


@pytest.mark.parametrize(
    "payload",
    [
        {"action": "probe", "args": VALID["probe"], "command": "rm -rf /"},
        {"action": "probe", "args": {**VALID["probe"], "path": "/etc/passwd"}},
        {"action": "read", "args": {**VALID["read"], "follow_links": True}},
    ],
    ids=["extra top-level field", "extra argument", "extra read option"],
)
def test_unknown_fields_are_refused_not_ignored(payload: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="extra"):
        DECISION.validate_json(json.dumps(payload))


@pytest.mark.parametrize(
    ("action", "changes"),
    [
        ("probe", {"ordered_ids": ["tests/test_a.py::test_writer"]}),
        ("probe", {"ordered_ids": ["4"]}),
        ("probe", {"ordered_ids": [True]}),
        ("probe", {"victim_id": -1}),
        ("probe", {"recipe": "restore", "handle": "env:TEST_ENV"}),
        ("read", {"span_id": "../../etc/passwd"}),
        ("read", {"span_id": "S18; cat ~/.ssh/id_rsa"}),
        ("submit", {"handle": "attr:os:environ"}),
        ("evidence", {"event_ids": ["E1", "seq=7"]}),
    ],
    ids=[
        "node ID",
        "number as text",
        "boolean",
        "negative handle",
        "literal environment key",
        "path as span",
        "shell after span",
        "literal attribute",
        "raw sequence number",
    ],
)
def test_only_issued_handle_shapes_validate(action: str, changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        parse(action, with_args(action, **changes))


@pytest.mark.parametrize("recipe", ["sham", "transfer", "prefix", "shell"])
def test_the_verifiers_recipes_and_invented_ones_cannot_be_asked_for(recipe: str) -> None:
    with pytest.raises(ValidationError):
        parse("probe", with_args("probe", recipe=recipe, handle="H2"))


def test_an_invented_action_is_refused() -> None:
    with pytest.raises(ValidationError) as refused:
        parse("shell", {"command": "id"})
    assert refused.value.errors()[0]["type"] == "union_tag_invalid"


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"recipe": "alone"}, "extra_forbidden"),
        ({"ordered_ids": [], "recipe": "pair"}, "too_short"),
        ({"recipe": "restore"}, "missing"),
        ({"handle": "H2"}, "extra_forbidden"),
        ({"recipe": "replay"}, "union_tag_invalid"),
    ],
)
def test_a_probe_has_exactly_the_fields_its_recipe_takes(
    changes: dict[str, Any], problem: str
) -> None:
    with pytest.raises(ValidationError) as refused:
        parse("probe", with_args("probe", **changes))
    assert problem in {error["type"] for error in refused.value.errors()}


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"ordered_ids": [4, 4]}, "only once"),
        ({"ordered_ids": [4, 9]}, "victim runs last"),
        ({"ordered_ids": [4, 9], "recipe": "restore", "handle": "H2"}, "victim runs last"),
    ],
)
def test_an_order_names_each_test_once_and_never_the_victim(
    changes: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        parse("probe", with_args("probe", **changes))


def test_alone_runs_the_victim_by_itself() -> None:
    decision = parse("probe", {"victim_id": 9, "recipe": "alone"})
    assert (decision.args.ordered_ids, decision.args.handle) == ((), None)
    with pytest.raises(ValidationError):
        parse("probe", {"ordered_ids": [], "victim_id": 9, "recipe": "alone"})


def test_the_schema_itself_says_which_fields_each_recipe_and_claim_takes() -> None:
    defs = decision_schema()["$defs"]

    def fields(name: str) -> tuple[set[str], set[str]]:
        shape = defs[name]
        assert shape["additionalProperties"] is False
        return set(shape["properties"]), set(shape["required"])

    assert fields("AloneArgs") == ({"recipe", "victim_id"}, {"recipe", "victim_id"})
    assert fields("PairArgs")[0] == {"recipe", "victim_id", "ordered_ids"}
    assert "handle" in fields("RestoreArgs")[1]
    assert "handle" in fields("MechanismClaim")[1]
    assert "handle" not in fields("WitnessClaim")[0]
    assert defs["PairArgs"]["properties"]["ordered_ids"]["minItems"] == 1


@pytest.mark.parametrize(
    ("action", "changes"),
    [
        ("probe", {"ordered_ids": list(range(MAX_ORDER + 1)), "victim_id": 999}),
        ("read", {"lines": 101}),
        ("read", {"lines": 0}),
        ("locate", {"limit": 0}),
        ("locate", {"limit": 21}),
        ("locate", {"query": ""}),
        ("locate", {"query": "x" * 201}),
        ("evidence", {"event_ids": [f"E{i}" for i in range(13)]}),
        ("evidence", {"event_ids": []}),
        ("submit", {"evidence_ids": []}),
    ],
    ids=[
        "129 tests",
        "101 lines",
        "no lines",
        "limit 0",
        "limit 21",
        "empty query",
        "long query",
        "13 receipts",
        "no receipts",
        "submission without evidence",
    ],
)
def test_every_cap_is_enforced(action: str, changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        parse(action, with_args(action, **changes))


def test_the_caps_themselves_are_allowed() -> None:
    parse("probe", with_args("probe", ordered_ids=list(range(MAX_ORDER)), victim_id=999))
    parse("read", with_args("read", lines=100))
    parse("locate", with_args("locate", limit=20))
    parse("evidence", with_args("evidence", event_ids=[f"E{i}" for i in range(12)]))


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"handle": None}, "string_type"),
        ({"claim_level": "order_witness"}, "extra_forbidden"),
        ({"victim": 4}, "value_error"),
    ],
)
def test_a_submission_claims_only_what_it_names(changes: dict[str, Any], problem: str) -> None:
    with pytest.raises(ValidationError) as refused:
        parse("submit", with_args("submit", **changes))
    assert problem in {error["type"] for error in refused.value.errors()}


def test_an_order_witness_names_no_handle() -> None:
    witness = {key: value for key, value in VALID["submit"].items() if key != "handle"}
    decision = parse("submit", witness | {"claim_level": "order_witness"})
    assert decision.args.handle is None


def test_free_text_is_bounded() -> None:
    with pytest.raises(ValidationError):
        parse("stop", VALID["stop"], short_reason="x" * 201)
    with pytest.raises(ValidationError):
        parse("stop", VALID["stop"], prediction="x" * 201)


def test_the_schema_is_tagged_and_closed() -> None:
    schema = decision_schema()
    assert schema["discriminator"]["propertyName"] == "action"
    assert set(schema["discriminator"]["mapping"]) == {tool.value for tool in Tool}
    objects = [
        definition for definition in schema["$defs"].values() if definition.get("type") == "object"
    ]
    assert objects
    assert all(definition.get("additionalProperties") is False for definition in objects)
    assert decision_schema() == schema
