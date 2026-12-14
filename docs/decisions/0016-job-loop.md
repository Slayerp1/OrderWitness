# ADR 0016: One job, one ledger run: references, a fixed fast path, then one paid decision at a time

- **Status:** Accepted
- **Date:** 2026-12-14

## Context

ADRs 0012 to 0015 built the parts of the blueprint's bounded loop: a ledger that reserves every action before it runs,
typed actions named by issued handles, a metered model boundary and a pinned local model. Nothing yet drove them as one
job. The blueprint's loop admits the task, binds the snapshot, image and policy, then repeatedly packs the context,
takes the fixed fast path or a model decision, checks it, and either stops, submits a frozen candidate or reserves
and runs one more action. Around it the blueprint sets rules: confirm the references before anything else, run the
deterministic path before any model call, end on two inconsistent references or two decisions in a row that learn
nothing, never promote an untested explanation, and freeze the best admissible pair when the search ends.

## Decision

**A job is one ledger run, and its identity names everything that decides it.** `ow investigate` admits a run keyed
by the repository, revision, incident digest and a policy hash. The policy hash covers a policy version, the model ID
(none for the fixed policy alone), the digests of the versioned prompts (`system/v1`, `task/v1`), the tools offered,
the output cap and the budget; the run is also bound to the source tree's digest and the image ID. So a different model or prompt is a different job, as the blueprint requires, and running the
same job again resumes it: every probe and decision already committed is answered from its receipt at no cost.
`--replay` shows a finished job from its ledger alone, with no lease, no runner and no model; a replay that reaches
the end of an unfinished record stops there with an error.

**The references come first and decide whether there is anything to explain.** The victim runs alone, expecting a
pass, then after the whole captured order, expecting the target failure. A reference that disagrees is retried once;
two disagreements close the job as `inconclusive` (`not_reproducible`). An order longer than 128 predecessors closes
it as `unsupported`. A retried reference is a new replay, never the earlier step's receipt shown again.

**The fixed policy runs before any model call.** If the static reading (ADR 0007) ranks a unique top suspect at
score 3 or more, the policy pairs it with the victim. If that fails with the target failure, and the suspect writes
exactly one issued environment key, the policy restores that key at the victim's boundary. If the victim then passes
and the restore changed something, the policy submits a mechanism claim on those two receipts. A simple case finishes
with no model call.

**Otherwise the model decides, one paid decision at a time, only between permitted actions.** Each request is the
versioned system prompt and a task prompt filled with data: the victim, its failure, the number of predecessors,
ranked suspects with the reasons the static reading gave, the issued state handles and their writers, every step so
far and the remaining budget. Source, test output and logs are never in it. The pack is fitted to 2,560 tokens by a
local estimate (three UTF-8 bytes per token plus eight per message, a little high for code and prose), dropping the
oldest steps first, so the same record renders the same prompt on replay without the model. The metered call still
counts the real tokens before it is paid for. The schema is narrowed to the job's handles and to the tools it can run:
probe, evidence, submit and stop. Locate and read wait for the code index.

**Stop rules are code, not prompt text.** A repeated probe or evidence request is answered from the earlier receipt
and marked as a repeat; two decisions in a row that learn nothing (repeats, refusals, unanswered calls) end the search
as `no_progress`. A stop decision ends it with the model's reason code. An exhausted budget or deadline ends it as
`budget`. With no model, a job the fixed policy cannot settle ends as `inseparable`.

**A claim is frozen only on the job's own receipts.** The submission handler accepts a claim only if it cites a
probe receipt of this job in which the polluter, then the victim, ran exactly and the victim failed with the target
failure. A mechanism claim must also cite a receipt in which restoring that same handle changed it and the victim
passed. A second submission is refused. When the search ends without a claim, the policy freezes the best witnessed
pair as an order-witness claim, and never a mechanism it has not seen rescued. A frozen claim moves the run to
`verifying`; a job without one is concluded `inconclusive` or `unsupported` with its stop reason.

**The controller proposes, and the verifier still decides.** A frozen mechanism claim can be written as the
candidate the independent verifier takes (`--candidate`, containers only). Nothing in the controller imports the
verifier, and a test enforces it.

## Measured

[ACTUAL RESULT, development cases only] On the thirteen development incidents, in containers
([results](../../results/job-loop/README.md)):

- **The fixed policy alone** settled four with no model call: two mechanism claims (parse_it `TEST_ENV`, identixone
  `IDENTIXONE_VERSION`), which the independent verifier then replayed and signed, and two order-witness claims. The
  other nine closed after the references, because the static reading named no single clear suspect. 32 replays in
  all, a median of 5 s a job.
- **With the pinned 1.5B and the untuned v1 prompts**, the model was asked on those eleven jobs and added nothing:
  25 decisions, all accepted by the schema, 22 of them repeats of probes already run, none with a prediction; every
  job ended `no_progress` with the fixed arm's claims. Its decisions took a median of 3.1 s.

So the fixed policy stays the default. It is also too narrow, because it never searches: the next step runs the
existing ranked narrowing before any model call, leaving the model only the choice between written state handles
that remain plausible once a pair is witnessed.

## Consequences

- The blueprint's "accepted simple case can finish without an LLM" holds: on the fixture project every commit tests
  the command end to end with real pytest processes and zero model calls, and two real repositories finished that
  way.
- Prompt and schema changes are made against these development observations, each with a regression case: decisions
  arrive without predictions because the schema lets them, and the model repeats probes the prompt lists as done.
- Only environment keys are issued as state handles to a job so far. Module attributes (ADR 0011) are verified, but
  the controller does not yet offer them.
- The verifier checks mechanism claims only; an order-witness claim is frozen and stored, and checking it falls to
  `ow witness` until the verifier has a pair-only mode.
- The model sees no source, because locate and read are not offered yet. Its choices rest on the static reading's
  reasons and on observations.
- Not decided here: the code index behind locate and read, the 7B model, and any tuning of the prompts, which must
  use development cases only.
