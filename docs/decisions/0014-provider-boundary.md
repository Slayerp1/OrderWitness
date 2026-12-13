# ADR 0014: One provider contract, and every model call paid for through the ledger

- **Status:** Accepted
- **Date:** 2026-12-13

## Context

ADR 0013 fixed what a model decision may say and how a malformed one is refused. Nothing yet obtains a decision
from a model, and nothing pays for one. The blueprint gives the provider boundary one signature, `decide(messages,
action_schema, limits)`, returning the action, the actual token usage, a finish reason and the provider's request
ID, and attaches rules to it:

- Prompts are truncated by measured tokens **before** a call, and the worst case of the remaining output is reserved.
- A transient provider error is retried at most twice, with jitter and `Retry-After`, within the reservation and the
  deadline. An outage is recorded as an outage.
- A lost acknowledgement for a paid request stays charged at its worst case (ADR 0012).
- One schema repair consumes a decision.
- The response's model ID is recorded, and switching models starts a distinct, labelled run.

Every commit must exercise these rules against a mock provider, because CI never calls a model and never downloads
weights. The local model also has to wait for measurements: this project's only machine has 8 GB of memory, half
the blueprint's minimum, so the 1.5B comparator comes before the 7B model, and both come behind this contract.

## Decision

**A provider is a small contract.** It names the model it is pinned to and its price per million tokens in
micro-dollars (zero for a local model). It counts a prompt's tokens exactly as it will bill them, schema included.
`decide` returns the reply's raw text, the input and output tokens the provider reports, a finish reason (`stop`, or
`length` when the output cap cut the reply), the request ID and the ID of the model that answered. A provider raises
a transient error only when it says the request was **not** processed: rate-limited or overloaded, optionally with a
`Retry-After`. Any other failure during a call means the request may have been processed and billed. The reply's
text is never trusted: it goes to the registry like any other model output.

**A stand-in model ships with the code.** `ScriptedProvider` answers from a script of replies and failures and
records every request it receives. It counts one token per four UTF-8 bytes, rounded up, plus four per message, and
cuts a reply that exceeds the output cap, reporting `length`. It is the mock provider every commit runs against. It
makes no decisions of its own, and its token counts say nothing about a real model's.

**Every call is one decision attempt in the ledger.** Before a call:

1. The prompt is measured with the provider's own count. One over the per-call input cap is refused before
   anything is reserved: shortening it is the context pack's job. The caps follow the blueprint's 8k profile for
   every model, local or hosted: at most 6,656 input and 1,536 output tokens, so one call never exceeds 8,192.
2. The output cap is the smaller of 1,536 and the run's remaining output tokens. With fewer than 32 left, a reply
   could not hold a decision, so the budget is exhausted.
3. One decision is reserved at its worst case (the measured input, the output cap and their price), the lease is
   renewed and the attempt is dispatched. Only then is the provider called, with a timeout that ends by the
   search deadline.

After the call, a reply that reports more tokens than were reserved breaks the contract: the attempt is charged its
worst case and the reply is refused. Otherwise its receipt (the text, the usage, the finish reason, the request ID,
the answering model and the retries) is written durably beside the ledger and then committed at the reported usage.
A reply from a model other than the pinned one is committed, because it was paid for, and then refused.

**Transient errors are retried inside the reservation.** At most two retries. Each waits the larger of the
`Retry-After` and an exponential backoff with full jitter, and only if the wait ends before the search deadline.
Nothing was processed, so the same reservation covers them. When the retries run out, the attempt commits as an
**outage**: one decision spent, no tokens, a receipt that says so. Counting the decision keeps a run that meets only
outages finite. **Any other failure is a lost acknowledgement:** the attempt is charged its worst case and the error
is raised again.

**A committed decision is never bought twice.** A decision's dispatch key is `run/decision/step/request`, where the
request digest covers the pinned model, the messages and the schema. A resumed run that derives the same request at
the same step is answered from the stored receipt, labelled reused, at no new cost, so a crash cannot buy a second
sample from the model. Resumption commits a dispatched decision whose receipt is on disk at its reported usage: a
worker that died after the reply but before the commit costs what the reply cost, not its worst case.

**A schema repair is a new decision.** The boundary does not judge the reply; the registry does. When the controller
asks the model to repair a refused decision, that request is the next step's decision, reserved and charged like any
other.

## Consequences

- The budgets, the retries, outages, lost acknowledgements, contract breaks and resumption are tested at every commit
  without a model. The same contract tests will run against the local model's adapter.
- A provider adapter must count tokens exactly, or overestimate them. One that undercounts has its replies refused.
- Not decided here: the llama.cpp adapter and the grammar derived from the decision schema, the prompt templates, the
  context pack's truncation, and a hosted adapter. They come with the local model, behind this contract.
