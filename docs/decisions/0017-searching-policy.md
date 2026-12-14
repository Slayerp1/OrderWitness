# ADR 0017: The fixed policy searches first; the model only chooses which handle to restore

- **Status:** Accepted
- **Date:** 2026-12-14
- **Supersedes:** the fast path and the model's role in [ADR 0016](0016-job-loop.md) (policy version 1)

## Context

ADR 0016's fixed policy tried one clear suspect and never searched. On the thirteen development incidents it settled
four and closed nine after the references, though ranked search finds a recorded polluter on all of them. The 1.5B
model, asked on those nine and the two witnesses with the v1 prompts, added nothing. 22 of its 25 decisions asked for
probes already run, and none carried a prediction, because the schema let it leave one out.

The blueprint's deterministic path comes before any model call, and the model is for when more than one plausible
state change survives. Its K1/K2 example is a polluter that writes two values, where the next probe should depend on
what the last one showed.

## Decision

**Policy version 2: the fixed policy narrows the captured order to one polluter, as ranked search does.** After the
references, the job tests the static reading's suspect tiers, strongest first, then narrows with order-preserving
delta debugging (ADRs 0004 and 0007). Every subset is one pair probe of the job, paid for in the ledger and shown in
its steps. The search keeps one replay in reserve for each issued state handle. If several tests fail the victim only
together, the search ends as `interaction`, a new stop reason, and the job closes as inconclusive. A clear suspect
is simply the first hypothesis, so a clear case costs what it did before.

**On the witnessed pair, the handles the polluter writes are restored one at a time.**
- If it writes none that are issued, the pair is frozen as an order witness.
- If it writes one, the policy restores it.
- If it writes several and the job has no model, the policy restores each in ranked order until one rescues the
  victim.

The first restore that changes its handle and rescues the victim becomes a mechanism claim on the pair's receipt and
its own. If none does, the pair is frozen.

**The model is asked only when the polluter writes several handles, and only which to restore.** The prompts are
`system/v2` and `task/v2`. They say the polluter is found, name the witnessed pair and its receipt, show what the
static reading found in the polluter, and list the handles it writes, each marked once restored. The call's schema
offers only these:
- restores of exactly that pair, on handles not yet restored;
- evidence;
- claims naming that polluter;
- stop.

Each probe must carry a prediction, and each claim or stop a reason, written after the action. A repeated restore
cannot be expressed, and once every handle is tried the restore variant is gone. The v1 prompts stay, unedited,
because published runs cite their digests.

## Measured

[ACTUAL RESULT, development cases only] Both arms ran on the same thirteen development incidents
([results/job-loop-search](../../results/job-loop-search/)):

| Arm | Mechanism | Order witness | Closed | Replays | Decisions | Time, total |
|:--|:--:|:--:|:--:|:--:|:--:|:--:|
| policy 1, fixed (ADR 0016) | 2 | 2 | 9 | 32 | 0 | 69 s |
| policy 2, fixed | **3** | 10 | 0 | 86 | 0 | 151 s |
| policy 2, with the 1.5B model | 2 | 11 | 0 | 81 | 6 | 359 s |

- **Search.** It narrowed every incident to one polluter. Each is the polluter the published ranked search found,
  and each is among those iPFlakies recorded for that victim. Five searches needed one pair probe, and eight needed
  four to seven.
- **Fixed policy, state handles.**
  - Eight polluters write no issued handle.
  - Three write one. Two of those were rescued (parse_it, identixone-version).
  - Two write several. On config-better the third restore, `XDG_CACHE_HOME`, rescued the victim. On wcraas none of
    the four did.
  - All three mechanism claims were verified by the independent verifier, five arms of three trials each, and
    signed as `mechanism_supported`.
- **The model was asked on two incidents, wcraas and config-better.**
  - It made 6 decisions, every one with a prediction or reason, none repeating a probe.
  - Each time it restored one handle, then claimed that handle as the mechanism though its restore had failed. The
    submission gate refused both claims. It then submitted the pair.
  - On config-better it never tried `XDG_CACHE_HOME`, so the model arm has one mechanism fewer than the fixed arm.

## Consequences

- The fixed policy is now the blueprint's D1 baseline inside the job loop: ranked narrowing, then exhaustive restores
  in the static reading's order. The model arm differs from it only in the order of restores and in when it stops or
  claims. That is the narrow question the blueprint's research extension asks, at matched replays.
- **The fixed policy stays the default.** On the development cases, the 1.5B model chose worse than the exhaustive
  order, and its false mechanism claims were stopped only by the gate. Asking it again needs a different model (the
  7B, if the owner approves its download) or prompts revised on these development cases. It must never be judged on
  held-out incidents first.
- The restore order could be cheaper without a model. On config-better the explaining key came last, and lexical
  overlap with the victim's name (`test_noxdg_cache`) would have put it first.
- Most real incidents never reach the model: a polluter that writes no issued handle, or one, is settled by the
  policy.
- Only environment keys are issued, so state the static reading cannot name (library state, class attributes, module
  dicts) still ends as an order witness.
