"""The only way from a model's output to an effect (ADR 0013).

Validation runs in a fixed order and stops at the first failure, before any handler
runs: malformed text, an invented action, arguments out of shape or bounds, a handle
this job never issued, and finally an action with no registered handler. A refusal is a
typed result the controller records like any other observation.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from enum import StrEnum

from pydantic import Field, ValidationError

from orderwitness.models.base import StrictModel
from orderwitness.tools.actions import DECISION, Decision, Tool
from orderwitness.tools.handles import HandleTable

MAX_DECISION_BYTES = 16 * 1024
MAX_OUTPUT_BYTES = 8 * 1024
MAX_MESSAGE_CHARS = 500
_CONTROL = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|[\x00-\x08\x0b-\x1f\x7f]")


class Refusal(StrEnum):
    """Why a decision never reached a handler."""

    MALFORMED = "MALFORMED"
    UNKNOWN_TOOL = "UNKNOWN_TOOL"
    BAD_ARGS = "BAD_ARGS"
    INVALID_REF = "INVALID_REF"


TOOL_ERRORS: dict[Tool, frozenset[str]] = {
    Tool.LOCATE: frozenset({"BAD_QUERY", "NO_INDEX"}),
    Tool.READ: frozenset({"STALE", "DENIED"}),
    Tool.PROBE: frozenset({"DRIFT", "TIMEOUT", "SETUP", "UNSUPPORTED"}),
    Tool.EVIDENCE: frozenset({"INVALID_REF"}),
    Tool.SUBMIT: frozenset({"MISSING_EVIDENCE", "CLOSED"}),
    Tool.STOP: frozenset(),
}
"""The typed failures each tool may report, as the blueprint lists them."""


class ToolFailureError(Exception):
    """Raised by a handler for one of its tool's declared failures."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class ToolResult(StrictModel):
    """What the controller records for one decision, refused or dispatched."""

    tool: Tool | None
    dispatched: bool
    code: str | None = None
    """A refusal or a declared tool failure; None when the handler succeeded."""
    message: str = Field(default="", max_length=MAX_MESSAGE_CHARS)
    output: str = ""
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.code is None


Handler = Callable[[Decision, HandleTable], str]


class Registry:
    """Maps each tool to one Python function; nothing else can be dispatched."""

    def __init__(self) -> None:
        self._handlers: dict[Tool, Handler] = {}

    def register(self, tool: Tool, handler: Handler) -> None:
        if tool in self._handlers:
            raise ValueError(f"{tool} already has a handler")
        self._handlers[tool] = handler

    def validate(self, raw: str | bytes, handles: HandleTable) -> Decision | ToolResult:
        """The typed decision, or the refusal that stops it before dispatch."""
        text = raw.encode() if isinstance(raw, str) else raw
        if len(text) > MAX_DECISION_BYTES:
            return _refused(None, Refusal.MALFORMED, "the decision is too long")
        try:
            parsed = json.loads(text)
        except (ValueError, UnicodeDecodeError):
            return _refused(None, Refusal.MALFORMED, "the decision is not JSON")
        if not isinstance(parsed, dict):
            return _refused(None, Refusal.MALFORMED, "the decision is not one JSON object")
        try:
            decision = DECISION.validate_json(text)
        except ValidationError as error:
            if any(
                problem["type"] == "union_tag_invalid" and not problem["loc"]
                for problem in error.errors()
            ):
                return _refused(None, Refusal.UNKNOWN_TOOL, f"known actions: {_known()}")
            return _refused(_tool(parsed), Refusal.BAD_ARGS, _describe(error))
        missing = handles.unresolved(decision)
        if missing:
            message = "not issued for this job: " + ", ".join(missing)
            return _refused(decision.action, Refusal.INVALID_REF, message)
        return decision

    def handle(self, raw: str | bytes, handles: HandleTable) -> ToolResult:
        """Validate one decision and, only if it passes, run its tool's handler."""
        decision = self.validate(raw, handles)
        if isinstance(decision, ToolResult):
            return decision
        return self.dispatch(decision, handles)

    def available(self) -> frozenset[Tool]:
        """The tools that have a handler."""
        return frozenset(self._handlers)

    def dispatch(self, decision: Decision, handles: HandleTable) -> ToolResult:
        """Run the handler of a decision that is already typed, after checking its handles.

        The controller's own decisions are built typed, so they skip parsing but not the
        handle check: a fixed policy can no more name an unissued handle than a model can.
        """
        missing = handles.unresolved(decision)
        if missing:
            message = "not issued for this job: " + ", ".join(missing)
            return _refused(decision.action, Refusal.INVALID_REF, message)
        handler = self._handlers.get(decision.action)
        if handler is None:
            return _refused(decision.action, Refusal.UNKNOWN_TOOL, "this tool is not available")
        try:
            output = handler(decision, handles)
        except ToolFailureError as failure:
            if failure.code not in TOOL_ERRORS[decision.action]:
                raise RuntimeError(
                    f"the {decision.action} handler reported an undeclared failure {failure.code}"
                ) from failure
            message = _bounded(str(failure))
            return ToolResult(
                tool=decision.action, dispatched=True, code=failure.code, message=message
            )
        capped, truncated = cap_output(output)
        return ToolResult(tool=decision.action, dispatched=True, output=capped, truncated=truncated)


def cap_output(text: str) -> tuple[str, bool]:
    """Strip terminal control sequences and cap at 8 KiB on a UTF-8 character boundary."""
    scrubbed = _CONTROL.sub("", text)
    encoded = scrubbed.encode()
    if len(encoded) <= MAX_OUTPUT_BYTES:
        return scrubbed, False
    return encoded[:MAX_OUTPUT_BYTES].decode(errors="ignore"), True


def _refused(tool: Tool | None, refusal: Refusal, message: str) -> ToolResult:
    return ToolResult(tool=tool, dispatched=False, code=refusal, message=_bounded(message))


def _describe(error: ValidationError) -> str:
    """Where and why the arguments failed, without echoing the values themselves."""
    parts = []
    for problem in error.errors(include_input=False, include_url=False):
        where = ".".join(str(part) for part in problem["loc"]) or "decision"
        parts.append(f"{where}: {problem['msg']}")
    return "; ".join(parts)


def _bounded(message: str) -> str:
    message = _CONTROL.sub("", message)
    return message if len(message) <= MAX_MESSAGE_CHARS else message[: MAX_MESSAGE_CHARS - 1] + "…"


def _tool(parsed: dict[str, object]) -> Tool | None:
    action = parsed.get("action")
    return Tool(action) if isinstance(action, str) and action in set(Tool) else None


def _known() -> str:
    return ", ".join(tool.value for tool in Tool)
