"""A job's decision schema: the general schema narrowed to the handles issued to that job.

The general schema accepts any well-formed handle, so a grammar compiled from it cannot know
which tests a job has, which one is its victim, or which receipts exist. A job's schema
replaces every reference with the handles actually issued: the victim is a constant, an
order lists only the other tests and is never longer than their number, and state handles,
spans and receipts are the ones issued so far. A variant that needs a handle the job does
not have is left out, and so is an action left with no variant, or one the job cannot run.

Narrowing only removes choices: whatever a job's schema admits, the general schema admits.
The registry still checks every reply against the handle table, and the rules no schema can
state (no test twice in an order) stay validators.
"""

from __future__ import annotations

import copy
from collections.abc import Collection
from enum import Enum
from typing import Any

from orderwitness.tools.actions import Tool, decision_schema
from orderwitness.tools.handles import HandleTable


class Ref(Enum):
    VICTIM = "victim"
    PREDECESSOR = "predecessor"
    ORDER = "order"
    STATE = "state"
    SPAN = "span"
    SPANS = "spans"
    EVENTS = "events"


_CLAIM = {
    "polluter": Ref.PREDECESSOR,
    "victim": Ref.VICTIM,
    "span_ids": Ref.SPANS,
    "evidence_ids": Ref.EVENTS,
}
NARROWED: dict[str, dict[str, Ref]] = {
    "AloneArgs": {"victim_id": Ref.VICTIM},
    "PairArgs": {"victim_id": Ref.VICTIM, "ordered_ids": Ref.ORDER},
    "RestoreArgs": {"victim_id": Ref.VICTIM, "ordered_ids": Ref.ORDER, "handle": Ref.STATE},
    "MechanismClaim": {**_CLAIM, "handle": Ref.STATE},
    "WitnessClaim": dict(_CLAIM),
    "ReadArgs": {"span_id": Ref.SPAN},
    "EvidenceArgs": {"event_ids": Ref.EVENTS},
    **{
        f"{action}Decision": {"evidence_ids": Ref.EVENTS}
        for action in ("Locate", "Read", "Probe", "Evidence", "Submit", "Stop")
    },
}
"""Every field of the general schema that names a handle, by definition and property."""


def job_schema(
    handles: HandleTable, victim: int, tools: Collection[Tool] | None = None
) -> dict[str, Any]:
    """The decision schema for one job, admitting only the handles issued to it.

    ``tools`` are the actions the job can run; stop is always offered. By default every
    action is.
    """
    tests = handles.issued_tests()
    if victim not in tests:
        raise ValueError(f"test {victim} was not issued for this job")
    choices: dict[Ref, list[Any]] = {
        Ref.PREDECESSOR: [test for test in tests if test != victim],
        Ref.STATE: list(handles.issued_states()),
        Ref.SPAN: list(handles.issued_spans()),
        Ref.EVENTS: list(handles.issued_events()),
    }
    choices[Ref.ORDER] = choices[Ref.PREDECESSOR]
    choices[Ref.SPANS] = choices[Ref.SPAN]
    schema = copy.deepcopy(decision_schema())
    definitions: dict[str, Any] = schema["$defs"]
    offered = set(Tool if tools is None else tools) | {Tool.STOP}
    impossible = {_decision(tool) for tool in Tool if tool not in offered}
    for name, fields in NARROWED.items():
        if name in impossible:
            continue
        properties = definitions[name]["properties"]
        required = set(definitions[name].get("required", ()))
        for field, ref in fields.items():
            narrowed = _narrow(properties[field], ref, victim, choices)
            if narrowed is None:
                if field in required:
                    impossible.add(name)
                    break
                del properties[field]
            else:
                properties[field] = narrowed
    _drop(schema, impossible)
    _prune(schema)
    return schema


def _decision(tool: Tool) -> str:
    return f"{tool.value.capitalize()}Decision"


def _narrow(
    field: dict[str, Any], ref: Ref, victim: int, choices: dict[Ref, list[Any]]
) -> dict[str, Any] | None:
    """The field admitting only issued handles, or None when it can hold none of them."""
    title = {"title": field["title"]} if "title" in field else {}
    if ref is Ref.VICTIM:
        return {**title, "type": "integer", "const": victim}
    options = choices[ref]
    kind = "integer" if ref in (Ref.PREDECESSOR, Ref.ORDER) else "string"
    if field.get("type") != "array":
        return {**title, "type": kind, "enum": options} if options else None
    if field.get("minItems", 0) > len(options):
        return None
    if not options:
        return {**title, "type": "array", "maxItems": 0, "default": []}
    longest = min(field.get("maxItems", len(options)), len(options))
    narrowed = {**field, "items": {"type": kind, "enum": options}, "maxItems": longest}
    return narrowed


def _target(reference: dict[str, Any]) -> str | None:
    ref = reference.get("$ref")
    return ref.rsplit("/", 1)[-1] if isinstance(ref, str) else None


def _drop(schema: dict[str, Any], impossible: set[str]) -> None:
    """Remove impossible definitions, and everything that cannot be written without them.

    A definition becomes impossible when a required field refers to an impossible one, or
    when a tagged union it holds loses every variant. The stop action names no handle, so
    the schema never loses every action.
    """
    definitions: dict[str, Any] = schema["$defs"]
    while impossible:
        for name in impossible:
            del definitions[name]
        emptied: set[str] = set()
        for name, owner in [("", schema), *definitions.items()]:
            fields = owner.get("properties", {})
            required = set(owner.get("required", ()))
            if any(_target(fields[f]) in impossible for f in required if f in fields):
                emptied.add(name)
                continue
            unions = [owner] if "oneOf" in owner else []
            unions += [field for field in fields.values() if "oneOf" in field]
            for union in unions:
                kept = [v for v in union["oneOf"] if _target(v) not in impossible]
                if len(kept) == len(union["oneOf"]):
                    continue
                union["oneOf"] = kept
                discriminator = union.get("discriminator", {})
                if "mapping" in discriminator:
                    discriminator["mapping"] = {
                        tag: ref
                        for tag, ref in discriminator["mapping"].items()
                        if ref.rsplit("/", 1)[-1] not in impossible
                    }
                if not kept:
                    emptied.add(name)
        if "" in emptied:
            raise ValueError("no decision is possible for this job")
        impossible = emptied


def _prune(schema: dict[str, Any]) -> None:
    """Remove the definitions nothing reachable from the root refers to any more."""
    definitions: dict[str, Any] = schema["$defs"]
    reached: set[str] = set()
    pending = [{key: value for key, value in schema.items() if key != "$defs"}]
    while pending:
        node = pending.pop()
        if isinstance(node, dict):
            target = _target(node)
            if target is not None and target not in reached:
                reached.add(target)
                pending.append(definitions[target])
            pending.extend(node.values())
        elif isinstance(node, list):
            pending.extend(node)
    for name in set(definitions) - reached:
        del definitions[name]
