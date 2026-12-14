# The searching job loop on the development incidents

[ACTUAL RESULT, 2026-12-14, development cases only] `ow investigate` with policy version 2
([ADR 0017](../../docs/decisions/0017-searching-policy.md)) on the same thirteen development incidents from eleven
repositories as the [first job-loop run](../job-loop/). Each job ran in containers on its recipe's image, with the
default budget: 12 decisions, 24 replays, 32,000 input and 3,000 output tokens. The held-out incidents were not used.
Every incident here is graded HIGH for contamination ([benchmark index](../../benchmark/public/README.md)).

Two arms ran on the same incidents, one job each:

- **fixed**: the fixed policy alone, with no model;
- **model**: the fixed policy, with the pinned Qwen2.5-Coder-1.5B-Instruct Q4_K_M
  (`qwen2.5-coder-1.5b-instruct-q4_k_m@3f891d6dd06b`, temperature 0, fixed seed; [ADR 0015](../../docs/decisions/0015-local-inference.md))
  asked only when the polluter writes several state handles, with the prompts `system/v2` and `task/v2` as first
  written.

**The fixed policy now makes a claim on all thirteen: three mechanism claims, all then verified and signed by the
independent verifier, and ten order witnesses.** The first policy made claims on four. **The model did worse than
the fixed policy.** It was asked on the only two incidents where that choice arose, and on config-better it stopped
before restoring the handle that explains the failure. The fixed policy found that handle.

| Incident | Fixed policy | Fixed policy, with the 1.5B model |
|:--|:--|:--|
| `parse_it-envvar` | **mechanism** `env:TEST_ENV`; 4 replays; 7 s | **mechanism** `env:TEST_ENV`; 4 replays, 0 decisions; 17 s |
| `identixone-version` | **mechanism** `env:IDENTIXONE_VERSION`; 4 replays; 4 s | **mechanism** `env:IDENTIXONE_VERSION`; 4 replays, 0 decisions; 15 s |
| `identixone-token` | order witness (`inseparable`); 3 replays; 3 s | order witness (`inseparable`); 3 replays, 0 decisions; 15 s |
| `identixone-environ` | order witness (`inseparable`); 3 replays; 3 s | order witness (`inseparable`); 3 replays, 0 decisions; 18 s |
| `wcraas_common-env` | order witness (`inseparable`); 7 replays; 7 s | order witness (the model's claim); 4 replays, 3 decisions; 31 s |
| `cornice.ext.swagger-spec` | order witness (`inseparable`); 8 replays; 10 s | order witness (`inseparable`); 8 replays, 0 decisions; 35 s |
| `scikit-hep-numpydataset` | order witness (`inseparable`); 8 replays; 30 s | order witness (`inseparable`); 8 replays, 0 decisions; 62 s |
| `ljson-delete` | order witness (`inseparable`); 8 replays; 16 s | order witness (`inseparable`); 8 replays, 0 decisions; 32 s |
| `vcdriver-config` | order witness (`inseparable`); 7 replays; 15 s | order witness (`inseparable`); 7 replays, 0 decisions; 35 s |
| `easypy-multiexception` | order witness (`inseparable`); 8 replays; 11 s | order witness (`inseparable`); 8 replays, 0 decisions; 24 s |
| `config-better-xdg-cache` | **mechanism** `env:XDG_CACHE_HOME`; 12 replays; 15 s | order witness (the model's claim); 10 replays, 3 decisions; 43 s |
| `chuda-verbose` | order witness (`inseparable`); 7 replays; 9 s | order witness (`inseparable`); 7 replays, 0 decisions; 14 s |
| `django-hug-camelcase` | order witness (`inseparable`); 7 replays; 21 s | order witness (`inseparable`); 7 replays, 0 decisions; 18 s |

Times are whole commands, measured by the shell. The model arm's times include starting and stopping the model
server, which is why its parse_it job took 17 s with no decision made.

| Arm | Claims | Replays | Decisions | Input / output tokens | Time, total (median) |
|:--|:--:|:--:|:--:|:--:|:--:|
| fixed | 13 (3 mechanism, 10 order witness) | 86 | 0 | 0 / 0 | 151 s (10 s) |
| model | 13 (2 mechanism, 11 order witness) | 81 | 6 | 8,103 / 668 | 359 s (24 s) |
| first policy, fixed ([job-loop](../job-loop/)) | 4 (2 mechanism, 2 order witness) | 32 | 0 | 0 / 0 | 69 s (5 s) |

## What the fixed policy did

Every job's references held on the first try: the victim passed alone, and the captured order failed with the target
failure. Then:

- **Search.** In all thirteen jobs the search narrowed the captured order to one polluter. That polluter is the one
  the published ranked search found for the same incident, and it is among the polluters iPFlakies recorded for that
  victim. On five incidents, the static reading's first hypothesis was the polluter, so the search took one pair probe.
  The other eight took four to seven pair probes. No job ended as an interaction or ran out of replays.
- **The polluter writes no issued state handle (eight incidents).**
  - In six, the static reading finds no shared-state write in the polluter at all.
  - In identixone-environ, it sees the environment changed through a computed key it cannot name.
  - identixone-token's key is refused by the credential policy.

  All eight pairs were frozen as order witnesses. They include django-hug, whose mechanism is a module attribute,
  signed through `ow freeze` ([ADR 0011](../../docs/decisions/0011-module-attribute-handles.md)). The job loop does
  not issue attribute handles yet.
- **It writes one (three incidents).** On parse_it and identixone-version, restoring the key rescued the victim and
  the policy claimed the mechanism. On vcdriver the polluter writes two keys, but one has a credential-like name and
  is never issued. Restoring the other left the victim failing, and the pair was frozen.
- **It writes several (two incidents).** On config-better the polluter writes three keys. The policy restored them in
  the order the static reading lists them, and the third, `XDG_CACHE_HOME`, rescued the victim. On wcraas it writes
  four keys and none rescued the victim. Restoring the first one, `COTTONTAIL_HOST`, made the victim fail
  differently, as the earlier single-key check had found ([results/search-heldout](../search-heldout/)).

## What the model did

It was asked on wcraas and config-better, three decisions on each:

- **Its first decision restored one handle, with a prediction.** On config-better it chose the first handle
  listed (`XDG_DATA_HOME`), the same one the fixed policy tried first; on wcraas it chose the third
  (`COTTONTAIL_USER`). Both restores changed the handle, and the victim still failed.
- **Its second decision claimed that handle as the mechanism, though the restore had just failed.** The submission
  gate refused both claims (`MISSING_EVIDENCE`), since no cited receipt shows that restore rescuing the victim.
- **Its third decision submitted the witnessed pair as an order witness, which was accepted.** On config-better the
  model never restored `XDG_CACHE_HOME`, so the mechanism the fixed policy found was lost.
- **What changed since the first run:**
  - every decision carried its prediction or reason (none of the first run's 25 did);
  - no decision repeated a probe (22 of 25 had);
  - no call was retried;
  - median 5.6 s per decision (slowest 7.6 s), and median 1,338 input tokens per decision.

## What it means

These are development cases, so they may be used to change the prompts and the policy, but none of this says how
either would do on held-out incidents.

- **The searching fixed policy is the default, and it stays the default.** It made a claim on every incident, its
  three mechanism claims were all signed, and it needs no model.
- **At this size, the model hurts.** It was asked only where the choice was real, and it lost one mechanism the
  exhaustive fixed order found. Its two unsupported mechanism claims were stopped by the gate, not by the model. On
  those two incidents it spent fewer replays (14 against 19) but more time (74 s against 22 s), because it stopped
  early and each decision took seconds.
- **The fixed order could be cheaper.** On config-better, the handle that explained the failure was the last one
  restored. The static reading does not see the victim name any of the three keys. The victim's name,
  `test_noxdg_cache`, does share a word with `XDG_CACHE_HOME`, so lexical overlap (one of the blueprint's ranking
  signals) would have put it first, with no model.
- **Most of what is left needs state adapters, not decisions.** Eight of the ten order witnesses involve a polluter
  that writes no issued environment key.

## Signed

The three mechanism claims were written as candidates (`ow investigate --candidate`). The independent verifier
replayed each with seeds it drew itself, five arms of three trials each, and signed it ([signed/](signed/)):

| Incident | Seed | Verdict |
|:--|:--:|:--|
| `parse_it-envvar` | 395906969 | mechanism_supported: alone 3/3 pass, pair 3/3 target, restore 3/3 pass, sham 3/3 target, transfer 3/3 target |
| `identixone-version` | 1366468383 | mechanism_supported: the same fifteen outcomes |
| `config-better-xdg-cache` | 149069775 | mechanism_supported: the same fifteen outcomes |

`ow check` accepts all three with the published [verifier key](../signed/verifier.pub). They were signed under the
owner's own account. The verifier is a separate program with its own key, but not yet a separate operating-system
identity. config-better's claim names the same polluter, victim and handle as the claim signed through `ow freeze`
in [results/signed](../signed/). This time the job found the polluter and the handle itself.

## Records

- `fixed/` and `model/` hold each job's report. Each report has the job's claim (with node IDs) or verdict and stop
  reason, every step as the model saw it (in handles, with no paths, values or test output), and what was paid and
  reused.
- `jobs.json` holds, for each job:
  - its exit status and time;
  - its run ID, image ID and source-tree digest (each equal to its recipe's);
  - its policy hash and model.

  It also records the code commit the jobs ran at (`4296b6a`) and the prompt digests.
- `signed/` holds the three candidates and their signed verdicts.

The ledgers and the model's raw replies are not published, because they would add nothing the reports do not show.
Each command was:

```bash
uv run ow investigate --project workspaces/<recipe> --incident benchmark/public/<incident>.json \
  --container <recipe image> --ledger <ledger.db> --json <arm>/<incident>.json \
  --candidate <incident>.candidate.json \
  [--model qwen2.5-coder-1.5b-instruct --weights qwen2.5-coder-1.5b-instruct-q4_k_m.gguf]
```

Each arm used a new ledger for all thirteen jobs, since the policy hash changed. A job run again in the same ledger
replays from it; `--replay` does so without a runner or the model.
