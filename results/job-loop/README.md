# The job loop on the development incidents

[ACTUAL RESULT, 2026-12-14, development cases only] `ow investigate` ([ADR 0016](../../docs/decisions/0016-job-loop.md))
on the thirteen development incidents from eleven repositories, each in containers on its recipe's image, with the
default budget: 12 decisions, 24 replays, 32,000 input and 3,000 output tokens. The held-out incidents were not used.
Every incident here is graded HIGH for contamination ([benchmark index](../../benchmark/public/README.md)).

Two arms ran on the same incidents, one job each:

- **fixed**: the fixed policy alone, with no model;
- **model**: the fixed policy, then the pinned Qwen2.5-Coder-1.5B-Instruct Q4_K_M
  (`qwen2.5-coder-1.5b-instruct-q4_k_m@3f891d6dd06b`, temperature 0, fixed seed; [ADR 0015](../../docs/decisions/0015-local-inference.md))
  with the prompts `system/v1` and `task/v1` as first written, never tuned.

**The fixed policy settled four of thirteen with no model call: two mechanism claims, both then verified and signed
by the independent verifier, and two order-witness claims. The model added nothing.** It was asked on the eleven
jobs the fixed policy could not settle and every one ended `no_progress` after two or three decisions, with the same
claims as the fixed arm.

| Incident | Fixed policy | Fixed policy, then the 1.5B model |
|:--|:--|:--|
| `parse_it-envvar` | **mechanism** `env:TEST_ENV`; 4 replays; 8 s | **mechanism** `env:TEST_ENV`; 4 replays, 0 decisions; 15 s |
| `identixone-version` | **mechanism** `env:IDENTIXONE_VERSION`; 4 replays; 8 s | **mechanism** `env:IDENTIXONE_VERSION`; 4 replays, 0 decisions; 13 s |
| `identixone-token` | order witness (`inseparable`); 3 replays; 5 s | order witness (`no_progress`); 3 replays, 2 decisions; 15 s |
| `identixone-environ` | closed, `inseparable`; 2 replays; 5 s | closed, `no_progress`; 2 replays, 2 decisions; 11 s |
| `wcraas_common-env` | order witness (`inseparable`); 3 replays; 5 s | order witness (`no_progress`); 4 replays, 3 decisions; 18 s |
| `cornice.ext.swagger-spec` | closed, `inseparable`; 2 replays; 4 s | closed, `no_progress`; 2 replays, 2 decisions; 10 s |
| `scikit-hep-numpydataset` | closed, `inseparable`; 2 replays; 9 s | closed, `no_progress`; 2 replays, 2 decisions; 16 s |
| `ljson-delete` | closed, `inseparable`; 2 replays; 5 s | closed, `no_progress`; 2 replays, 2 decisions; 13 s |
| `vcdriver-config` | closed, `inseparable`; 2 replays; 7 s | closed, `no_progress`; 3 replays, 3 decisions; 26 s |
| `easypy-multiexception` | closed, `inseparable`; 2 replays; 4 s | closed, `no_progress`; 2 replays, 2 decisions; 12 s |
| `config-better-xdg-cache` | closed, `inseparable`; 2 replays; 3 s | closed, `no_progress`; 3 replays, 3 decisions; 20 s |
| `chuda-verbose` | closed, `inseparable`; 2 replays; 2 s | closed, `no_progress`; 2 replays, 2 decisions; 9 s |
| `django-hug-camelcase` | closed, `inseparable`; 2 replays; 4 s | closed, `no_progress`; 2 replays, 2 decisions; 13 s |

Times are whole commands, measured by the shell. The model arm's include starting and stopping the model server,
which is why its parse_it job took 15 s with no decision made.

| Arm | Claims | Replays | Decisions | Input / output tokens | Time, total (median) |
|:--|:--:|:--:|:--:|:--:|:--:|
| fixed | 4 (2 mechanism, 2 order witness) | 32 | 0 | 0 / 0 | 69 s (5 s) |
| model | 4 (the same) | 35 | 25 | 22,696 / 1,721 | 191 s (13 s) |

## What the fixed policy did

Every job first ran the victim alone, which passed, and then the whole captured order, which failed with the target
failure: thirteen of thirteen references held on the first try. Then:

- **parse_it and identixone-version:** the static reading ranked one predecessor at score 3 or more, writing one
  environment key. The pair failed, restoring the key rescued the victim, and the policy submitted a mechanism claim
  on those two receipts. Both name the same polluter and handle as the claims already signed through `ow freeze`
  ([results/signed](../signed/)).
- **identixone-token:** the clear suspect's pair failed, but its key's name is refused by the credential policy, so
  no handle was issued and the witnessed pair was frozen as an order witness.
- **wcraas_common-env:** the clear suspect's pair failed, but it writes four keys, so the policy did not pick one.
  The witnessed pair was frozen. A single-key check had already found `COTTONTAIL_HOST` sufficient but not
  necessary ([results/search-heldout](../search-heldout/)).
- **The other nine closed after the references**, because the static reading named no clear suspect: six have no
  write it can see (cornice, scikit-hep, ljson, easypy, chuda, django-hug), two have many tests tied at the top
  score (six in vcdriver, ten in config-better), and identixone-environ's only suspect scores 2. The fixed policy
  does not search; ranked search ([ADR 0007](../../docs/decisions/0007-ranked-polluter-search.md)) found a recorded
  polluter on all of these.

## What the model did

- 25 decisions, all accepted by the schema and the registry, at a median of 3.1 s each (p95 4.5 s, slowest 5.0 s);
  median 731 input and 84 output tokens. No call was retried.
- **22 of the 25 repeated a probe already run**, so they were answered from the earlier receipt and no replay was
  spent. Eight jobs began with the model asking for the victim alone again, though the prompt listed it as done.
- The other three were new restore probes over the whole captured order, on config-better, vcdriver and wcraas. Each
  restore changed its handle and the victim still failed. On wcraas the model also moved the polluter to the front of
  the order, an experiment the tools allow but no search needs.
- **No decision carried a prediction, a reason or cited evidence.** The schema makes them optional, and the grammar
  let the model leave them out every time.
- Every job it was asked ended after two decisions in a row that learned nothing (`no_progress`). The claims it ended
  with were frozen by the fixed policy.

## What it means

At this size and with these prompts, the model is not useful, and the fixed policy stays the default, as the blueprint
requires when a simpler policy does as well at lower cost. These are development cases: they may be used to change
the prompts and the schema, and each change gets a regression case from these observations, but none of this says how
a changed policy would do on held-out incidents.

The fixed policy is too narrow: it pairs one clear suspect and never searches. The deterministic search already
exists, so the next step puts ranked narrowing into the fixed path and leaves the model only the question it is meant
for: which of several written state handles explains a witnessed pair.

## Signed

The two mechanism claims were written as candidates (`ow investigate --candidate`), replayed by the independent
verifier with seeds it drew itself, five arms of three trials each, and signed ([signed/](signed/)):

| Incident | Candidate | Seed | Verdict |
|:--|:--|:--:|:--|
| `parse_it-envvar` | `1b7bd65d36292a9e` | 2108729054 | mechanism_supported: alone 3/3 pass, pair 3/3 target, restore 3/3 pass, sham 3/3 target, transfer 3/3 target |
| `identixone-version` | `b27eadbabf55be96` | 2128210305 | mechanism_supported: the same fifteen outcomes |

`ow check` accepts both with the published [verifier key](../signed/verifier.pub). Both were signed under the
owner's own account: the verifier is a separate program with its own key, but not yet a separate operating-system
identity.

## Records

- `fixed/` and `model/` hold each job's report: its claim (with node IDs) or verdict and stop reason, every step as
  the model saw it (in handles, with no paths, values or test output), and what was paid and reused.
- `jobs.json` holds each job's exit status, time, run ID, image ID, source-tree digest (each equal to its recipe's),
  policy hash and model, the code commit the jobs ran at (`e8daab3`), and the prompt digests.
- `signed/` holds the two candidates and their signed verdicts.

The ledgers and the model's raw replies are not published: they would add nothing the reports do not show. Each
command was:

```bash
uv run ow investigate --project workspaces/<recipe> --incident benchmark/public/<incident>.json \
  --container <recipe image> --ledger <ledger.db> --json <arm>/<incident>.json \
  --candidate <incident>.candidate.json \
  [--model qwen2.5-coder-1.5b-instruct --weights qwen2.5-coder-1.5b-instruct-q4_k_m.gguf]
```

Each arm used one ledger for all thirteen jobs. A job run again in the same ledger replays from it; `--replay` does so
without a runner or the model.
