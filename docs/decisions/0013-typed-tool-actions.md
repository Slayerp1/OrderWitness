# ADR 0013: Typed tool actions, issued handles and a registry that refuses before dispatch

- **Status:** Accepted
- **Date:** 2026-12-12

## Context

The local model is the vertical slice's last missing piece. Before any model output reaches the broker, there has to
be a fixed answer to what a model may say, and to what happens when it says something else. The blueprint fixes the
interface (four tools and one submission) and several invariants depend on it:

- **No literal model-supplied values reach execution.** The model names opaque handles: integer test handles, span
  IDs and state-handle IDs. The broker owns paths, processes, credentials and interventions.
- **Untrusted inputs are data.** Source, logs and guest output can contain text that asks for something forbidden;
  permissions are enforced in code, never in a prompt.
- **Each handle is issued for one immutable job**, and an unknown or foreign reference is `INVALID_REF`.
- Invented tool names are rejected **before dispatch**, and tool output is scrubbed and capped at 8 KiB with a typed
  truncation flag.

## Decision

**A decision is one strict, tagged JSON object.** It follows the blueprint's prompt skeleton:
`{action, args, prediction, evidence_ids, short_reason}`. `action` is the tag and selects the shape of `args`:

| Action | Arguments | Limits |
|:--|:--|:--|
| `locate` | `query`, `kind`, `limit` | query 1–200 characters; `kind` from a fixed list; limit 1–20 |
| `read` | `span_id`, `offset`, `lines` | an issued span; at most 100 lines |
| `probe` | `ordered_ids`, `victim_id`, `recipe`, `handle` | integer test handles; at most 128 in order; recipe `alone`, `pair` or `restore` |
| `evidence` | `event_ids`, `fields` | 1–12 issued event IDs; fields from a fixed list |
| `submit` | `polluter`, `victim`, `handle`, `span_ids`, `evidence_ids`, `claim_level` | `mechanism` needs a state handle, `order_witness` must not name one |
| `stop` | `reason` | a reason code from a fixed list |

Every model is strict, frozen and rejects unknown fields, so an extra `command` or `path` key is a schema error, not
something ignored. Test handles are integers, spans `S<n>`, state handles `H<n>` and receipts `E<n>`; a node ID, a
path or `env:NAME` written by the model is a schema error. The model may ask only for the probe recipes the
blueprint gives the search: the victim alone, the ordered tests then the victim, and the same with one state handle
restored at the victim's boundary. Sham and transfer belong to the verifier's fixed schedule and cannot be asked for.
`prediction` and `short_reason` are bounded text that is stored, never executed.

**Handles are issued per job.** A handle table belongs to one job. It issues test, span, state and event handles as
the broker learns about them, in that order, so a replayed job issues the same handles, and it resolves them back. A
handle reaches only what this job's table issued: one it never issued does not resolve, whatever its spelling, and
nothing another job learned can be reached through it.

**The registry is the only way from model output to an effect.** Each tool kind maps to one Python function.
Validation runs in a fixed order and stops at the first failure, before any handler runs:

1. not JSON, or not one object: `MALFORMED`;
2. an action the schema does not know: `UNKNOWN_TOOL`;
3. arguments of the wrong shape or out of bounds: `BAD_ARGS`;
4. a handle this job never issued: `INVALID_REF`;
5. a known action with no registered handler: `UNKNOWN_TOOL`.

A refusal is a typed result the controller records like any other observation; it never raises into the loop.
Handlers return text that is capped at 8 KiB on a UTF-8 boundary with a truncation flag. The decision schema is
exported as plain JSON Schema, so the local grammar and a hosted tool definition come from one source.

## Consequences

- The injection tests can be written now, without a model: decisions that try a node ID, a path, a literal
  environment key, an extra field, a sham or transfer recipe or an invented tool are all refused before dispatch.
- The handlers themselves (locate over a code index, read, probe through the ledger, evidence, submit) come with the
  controller. Until then the registry is exercised with stand-in handlers.
- Not decided here: tool descriptions for the prompt, token accounting and the provider adapter. Those come with
  the local model.

## Amendment, 2026-12-13: the probe and evidence handlers

The first two handlers are real; locate, read and submit come with the code index and the controller.

- **Probe** resolves the decision's test and state handles through the job's table and replays the named tests,
  then the victim, in a fresh guest. The `restore` recipe restores the one issued state handle at the victim's
  boundary. Every replay goes through the metered runner (ADR 0012): paid for before it starts, its receipt kept
  beside the ledger, and the restore part of its dispatch key. The metered runner itself refuses sham, transfer and
  capture. A replay that hit its time limit, ran other tests than asked, did not finish, or whose restore the guest
  did not apply is a typed failure (`TIMEOUT`, `DRIFT`, `SETUP`, `UNSUPPORTED`) that names its receipt; a guest
  that never started is `SETUP` and is charged in full.
- **What the model sees of a replay** is derived from the stored receipt alone: the victim's outcome against the
  target, the invalid-evidence reason, the tests that ran as handles (a test this job never issued is counted,
  not named), the normalized failure phase and exception type, the duration, and the restored handle with whether
  it had changed. The output tail, assertion messages, source locations and captured values never cross. Whether a
  probe was paid for or answered from an earlier receipt stays in the ledger: a replayed job must show the model
  exactly what it saw the first time.
- **Evidence** shows the named receipts of this job again, only the fields asked for, after checking each is the
  receipt the ledger committed. Each lookup is one read, reserved as one tool call (ADR 0014's metering, applied to
  reads), so reads count against the job's 48 tool calls.
