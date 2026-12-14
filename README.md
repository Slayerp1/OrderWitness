<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.svg">
  <img alt="OrderWitness: find the earlier test that breaks yours, with evidence you can replay" src="docs/assets/banner-light.svg" width="100%">
</picture>

<p>
  <a href="https://github.com/professor3333/OrderWitness/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/professor3333/OrderWitness/actions/workflows/ci.yml/badge.svg?branch=main"></a>
  <a href="https://github.com/professor3333/OrderWitness/releases"><img alt="Latest release" src="https://img.shields.io/github/v/release/professor3333/OrderWitness?include_prereleases&sort=semver"></a>
  <img alt="Python 3.12" src="https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white">
  <img alt="Guests tested: Python 3.6, 3.8 and 3.12" src="https://img.shields.io/badge/guests%20tested-Python%203.6%20%C2%B7%203.8%20%C2%B7%203.12-4B8BBE">
  <a href="LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/badge/license-Apache--2.0-blue"></a>
  <img alt="Types: mypy strict" src="https://img.shields.io/badge/types-mypy%20strict-2A6DB2">
  <a href="https://github.com/astral-sh/ruff"><img alt="Ruff" src="https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json"></a>
  <img alt="Status: early development" src="https://img.shields.io/badge/status-early%20development-orange">
</p>

**[Quick start](#quick-start)** · **[Results](#results-on-real-repositories)** · **[How it works](#how-it-works)** · **[Isolation](#isolation-tested-from-inside)** · **[Roadmap](#roadmap)** · **[Design decisions](docs/decisions/)**

</div>

<br>

A test goes red in CI. You rerun it on its own and it passes. Something that ran **earlier** changed shared state, such
as an environment variable or a module-level value, and the green retry threw that evidence away.

**OrderWitness** replays the failure in disposable, locked-down containers until it can name the earlier test
responsible. Every claim is backed by fresh-process trials that anyone can rerun.

> [!NOTE]
> **Early development.** Polluter search, the five-arm verification protocol and an independent signing verifier
> work today, in isolated containers, on fixture projects and on real repositories, eight of them with a signed
> mechanism. A job ledger that reserves every action's worst case now meters polluter search on request, so a search
> run again resumes instead of paying twice. Model calls are paid for through the same ledger, and a pinned local
> model (the 1.5B comparator) now answers through it, held to a grammar narrowed to each job's handles. The agent
> loop that uses it and the GitHub check are next. Anything marked *planned* below is design, not a feature.

## Results on real repositories

Pairs recorded by the iPFlakies dataset, replayed in their **full repositories** on each project's own interpreter,
inside isolated containers. Search counts single exploratory replays out of a budget of 24. The other columns are
unanimous results over three fresh trials per arm:

| Repository | Guest | Fault families | Polluter found by search | Order witness | Mechanism | Signed by the verifier |
|:--|:--|:--:|:--|:--|:--|:--|
| [`naorlivne/parse_it`](docs/case-studies/parse_it.md) @ `886d7de` | Python 3.8 · pytest 6.2 | 1 | ✅ 7 replays; 3 ranked | established | **supported**: `TEST_ENV` | ✅ claim and control |
| [`identixone/identixone-python`](docs/case-studies/identixone-python.md) @ `232e5df` | Python 3.6 · pytest 5.2 | 3 | ✅ all 3, 7–8 replays each; 3 ranked | established in all 3 | **supported**: `IDENTIXONE_VERSION`; 2 refused by the credential policy | ✅ claim and control |
| [`kade-robertson/config-better`](results/bundles/config-better-claim-XDG_CACHE_HOME/report.md) @ `c14638d` | Python 3.8 · pytest 7.0 | 1 | ✅ 8 replays | established | **supported**: `XDG_CACHE_HOME` | ✅ claim and control |
| [`jounderwood/django-hug`](results/bundles/django-hug-claim-djhug.settings-Settings._Settings__shared_state/report.md) @ `778b16f` | Python 3.7 · pytest 7.0 | 1 | ✅ 7 replays | established | **supported**: a class-level shared-state dict, `attr:djhug.settings:Settings._Settings__shared_state` | ✅ claim and control |
| [`cesar-rodriguez/terrascan`](results/bundles/terrascan-claim-terrascan.terrascan-jsonOutput/report.md) @ `fd4ca9d` | Python 3.8 · pytest 6.0 | 1 | ✅ 4 replays | established | **supported**: a module-level findings dict, `attr:terrascan.terrascan:jsonOutput` (held out) | ✅ claim and control |
| [`ganehag/pyMeterBus`](results/bundles/pyMeterBus-claim-meterbus.globals-g.debug/report.md) @ `bc853aa` | Python 3.7 · pytest 7.0 (amd64) | 1 | ✅ 8 replays | established | **supported**: a class flag, `attr:meterbus.globals:g.debug` (held out) | ✅ claim and control |
| [`thegetty/crom`](results/bundles/crom-claim-cromulent.model-factory.auto_id_type/report.md) @ `98bb6be` | Python 3.8 · pytest 7.0 | 1 | ✅ 7 replays; 6 ranked | established | **supported**: a setting on a module-level factory, `attr:cromulent.model:factory.auto_id_type` (held out) | ✅ claim and control |
| [`mehdisadeghi/clashogram`](results/bundles/clashogram-claim-LANG/report.md) @ `5b8cc18` | Python 3.6 · pytest 7.0 | 1 | ✅ 8 replays; 5 ranked | established | **supported**: `LANG` (held out) | ✅ claim and control |

Search sees only each incident's captured order, never the dataset's labels, yet it named a recorded polluter every
time. [Ranked search](results/search-ranked/) found the same polluters in 3 replays each, from a static reading of the
tests; these are development cases, so it stays opt-in. parse_it and identixone-python were chosen by hand; the other
six came out of the [pre-registered screening](results/screening/), so nobody picked them. django-hug's state is not
an environment variable but a class-level dict, tested with a [module-attribute
handle](docs/decisions/0011-module-attribute-handles.md) restored in place; of the three screened incidents with such
state, it is the one whose single handle explains the failure ([stage 2](results/attribute-handles/)). terrascan,
pyMeterBus and crom are held out: the attribute adapter was not developed on them, and their handles and controls were
written down before anything ran ([held-out check](results/attribute-handles/)). clashogram is held out the same way,
from a later batch. Each mechanism also has a near-miss control that correctly ends as *order witness only*: the
lowercase `test_env`, the unprefixed `VERSION`, `XDG_CONFIG_HOME`, which the same polluter sets but this victim never
reads, django-hug's class default with the setting's own name, terrascan's `Rules.rules`, a list the polluter also
changes but the exit code ignores, an untouched attribute on pyMeterBus's flag class, a crom factory setting the
polluter reassigns to its existing value, and `LANGUAGE`, which clashogram's victim sets again itself. All eight
claims and all eight controls were replayed from scratch by the independent verifier, with seeds it chose, and signed.
The [verdicts and public key](results/signed/) are published, and each one also ships as an [evidence
bundle](results/bundles/) with a reviewer's report. Replayed offline, all sixteen bundles reproduced their verdicts, on
the development machine and on a [fresh GitHub-hosted runner](results/reproduction/) (Linux, x86_64). The test suite
checks every verdict and bundle on each commit.

### How often do recorded pairs reproduce?

Both repositories above were chosen by hand. To measure the rate without choosing, the first sixty repositories of a
[pre-registered, seeded screening order](results/screening/) were screened in order, none skipped, under fixed
environment rules ([ADR 0008](docs/decisions/0008-pre-registered-screening.md)):

| Positions | Reproduced | Not confirmed | Invalid run | Victim fails alone | Pair not collected | Collection failed | Build failed | Unsupported Python | Source gone |
|:--|:--:|:--:|:--:|:--:|:--:|:--:|:--:|:--:|:--:|
| 0–9 | **2** | 3 | 0 | 2 | 0 | 1 | 0 | 1 | 1 |
| 10–19, with scratch copies | **6** | 2 | 0 | 0 | 0 | 0 | 0 | 2 | 0 |
| 20–29, with scratch copies | **6** | 0 | 1 | 0 | 0 | 0 | 0 | 2 | 1 |
| 30–39, with scratch copies | **4** | 1 | 3 | 0 | 0 | 1 | 1 | 0 | 0 |
| 40–49, with scratch copies | **4** | 1 | 0 | 0 | 1 | 1 | 1 | 2 | 0 |
| 50–59, with scratch copies | **5** | 2 | 1 | 0 | 0 | 0 | 1 | 1 | 0 |
| **All 60** | **27** | 9 | 5 | 2 | 1 | 3 | 3 | 8 | 2 |

**27 of 60** became confirmed incidents: `wcraas_common` and `cornice.ext.swagger` in the first batch; `ljson`,
`vcdriver`, `easypy`, `config-better`, `chuda` and `django-hug` in the second; `authnzerver`, `pydbvolve`,
`epsagon-python`, `terrascan`, `coinbase-commerce-python` and `pyMeterBus` in the third; `metcli`, `logx`, `crom`
and `sqs-polling` in the fourth; `anonapi`, `webssh`, `fissa` and `tokendito` in the fifth; and `clashogram`,
`myr-base`, `limitediterables`, `multiindex` and `knack` in the sixth. The later batches ran with a
[writable scratch copy](docs/decisions/0009-scratch-copy-workspace.md) of the source, adopted after the first batch
showed tests writing into their working directory; whether any of their twenty-five needed it was not tested.

Of the thirty-three that did not reproduce, nine reproduced a pair in isolation but not as an incident: in eight, a
test placed between polluter and victim cleaned the state, failed, or polluted as well, and one suite's orders run at
the confirmation time limit. Eleven hit interpreter or runner limits (eight declare only Python 3.5 or older; one pins
a pytest too old for the runner; one runs each pair for over a minute; one pins a pytest that names tests in an older
format), two need what a guest cannot give (a live service, and a writable working directory before scratch copies),
seven fail in the protocol's fixed environment or because the recorded polluter cannot pass alone (four polluters
fail alone, two old pins cannot work with the cutoff's dependencies, and one dependency cannot be built), two need a
compiler the build image lacks, and two are gone. Only three of the twenty-seven incidents are driven purely by
environment variables (`wcraas_common`, `config-better`, `clashogram`); the others share state through module globals
and functions, class and instance attributes, registries, factory counters, framework options, pytest fixtures,
cached clients and database engines, logging handlers, `sys.modules` and library internals. The sixth batch's five
have not been used to develop anything, so they are the next held-out set for ranked search and attribute handles.
Sixty repositories is still a rough estimate.

### Does the agent decide anything yet?

Not usefully. [ACTUAL RESULT, development cases only] `ow investigate` ran each of the thirteen development
incidents as a ledger job. Since [ADR 0017](docs/decisions/0017-searching-policy.md), its fixed policy narrows the
captured order to one polluter as ranked search does, then restores the environment keys that polluter writes, one
at a time ([results](results/job-loop-search/README.md)):

- **The fixed policy alone made a claim on all thirteen, with no model call.** Every polluter it found is one that
  iPFlakies recorded. Three of the claims are mechanisms, parse_it's, identixone's and config-better's, and the
  independent verifier replayed and signed all three. The other ten are order witnesses, and on eight of them the
  polluter writes no environment key the job can name.
- **The pinned 1.5B model is asked only when the polluter writes several keys.** That happened twice. Both times it
  restored one key, then claimed that key as the mechanism although its restore had failed. The submission gate
  refused both claims, and the model settled for the pair. On config-better it never tried the key that explains the
  failure, so the model arm has one mechanism fewer.

The fixed policy stays the default. The first version of the loop, which did not search, settled four of the
thirteen ([results](results/job-loop/README.md)).

### parse_it in detail

The iPFlakies dataset records an order-dependent pair in
[`naorlivne/parse_it`](https://github.com/naorlivne/parse_it). OrderWitness replayed it in its **full repository**,
with real pytest collection, setup and teardown, inside isolated containers on the project's own Python 3.8
environment. It named the shared value responsible, the environment key `TEST_ENV`:

<p align="center">
  <img alt="Terminal output of ow verify on parse_it: all five arms hold for env:TEST_ENV. The victim passes alone, fails after the polluter, passes when TEST_ENV is restored, still fails after a sham restore, and fails when only a donor's TEST_ENV is transferred; mechanism supported" src="docs/assets/verify-parse-it.svg" width="100%">
</p>

| Check | Fresh trials | Outcome |
|:--|:--:|:--|
| Full suite in natural order | 1 | 123 of 123 pass |
| Victim alone | 3 | `pass` ×3 |
| Reconstructed 14-test failing order (`ow confirm`) | 3 | `target_fail` ×3: **incident confirmed** |
| Polluter, then victim (`ow witness`) | 3 | `target_fail` ×3: **order witness established** |
| Unrelated predecessor, then victim (control) | 3 | `pass` ×3: not a witness |
| Restore `TEST_ENV`, sham restore, transfer from fresh donors (`ow verify`) | 3 each | `pass`, `target_fail`, `target_fail`: **mechanism supported** |
| Same five arms for the lowercase `test_env` (control) | 3 each | restore fails, transfer fails: order witness only |

<sub>Measured 2026-12-01 to 2026-12-04 on aarch64. The case studies cover environments, fidelity findings and exact
reproduction steps: <a href="docs/case-studies/parse_it.md">parse_it</a>,
<a href="docs/case-studies/identixone-python.md">identixone-python</a>. Raw reports are in
<a href="results/">results/</a>; none contains a captured value.</sub>

## How it works

A claim is only as strong as the experiment behind it. OrderWitness climbs a ladder of controlled replays, and every
rung must hold in **every** fresh trial:

```mermaid
flowchart LR
    I["Incident<br/>captured order · victim<br/>target signature"]
    C["ow confirm<br/>victim alone ×3<br/>captured order ×3"]
    S["ow search<br/>order-preserving narrowing<br/>≤ 24 replays"]
    W["ow witness<br/>victim alone ×3<br/>polluter → victim ×3"]
    OW(["Order witness"])
    F["ow freeze<br/>claim pinned to<br/>source tree + image"]
    V["ow-verifier<br/>its own seed · five arms ×3<br/>signs the verdict"]
    MS(["Mechanism supported<br/>signed"])
    OO(["Order witness only<br/>cause left empty"])
    I --> C --> S --> W --> OW
    OW --> F --> V
    V -- every arm holds --> MS
    V -- any arm fails --> OO
    classDef done stroke:#2da44e,stroke-width:3px
    classDef partial stroke:#bf8700,stroke-width:2px
    class OW,MS done
    class OO partial
```

1. **Confirm the incident.** The victim must pass alone, and the full captured order must fail with the incident's
   *target signature*: phase, exception type and the innermost failing line inside the project.
2. **Find the polluter.** `ow search` narrows the captured order with order-preserving delta debugging, trying
   chunks and their complements until removing any single remaining test stops the failure. It copes with cleaners
   and reports interactions. Each probe is one replay within a fixed budget. With `--strategy ranked`, it first
   tests the predecessors that a static reading of the source says write shared state, and records each guess as a
   hypothesis that held or failed.
3. **Witness the pair.** The polluter, run right before the victim, must reproduce that exact failure in every
   trial, while the victim keeps passing alone.
4. **Name the mechanism.** Restoring one shared value before the victim must rescue it. A sham restore of an
   untouched placebo key must not. Transferring only that value, captured from a fresh donor run, into a clean victim
   must break it the same way. If any arm fails, only the order witness stands and the cause stays empty.
   Captured values never leave memory: reports record only whether a state changed.
5. **Have it accepted by someone else.** The tool that proposes a mechanism can't accept it. `ow freeze` pins the
   claim to the project's tree digest and the image's content-addressed ID. `ow-verifier` is a separate program with
   its own signing key: it re-checks the tree, draws its own schedule seed, runs all five arms itself and signs the
   verdict. Anyone can check that verdict with the public key alone, using `ow check`. A tree that changed since the
   freeze gets a signed *stale* verdict, and nothing runs.

Trials run in a seeded, shuffled schedule, each in a brand-new process. A trial that times out, drifts from the
requested order, hits a collection error, has a predecessor that didn't pass, or skips the victim is classified
`invalid` with a typed reason. **It never counts as evidence.**

```mermaid
flowchart LR
    subgraph host["Controller · Python 3.12"]
        CLI["ow CLI"] --> PR["probe<br/>seeded schedule · strict classifier"]
        PR --> RUN["ContainerRunner"]
        REC["typed receipts"] --> PR
    end
    subgraph guest["Disposable container · the project's own Python"]
        PY["pytest + ow_recorder"]
    end
    subgraph verifier["Verifier · its own program, key and account"]
        VER["ow-verifier<br/>own seed · own replays"] --> SIG["Ed25519-signed verdict"]
    end
    RUN -- "exact order · read-only source · no network" --> PY
    PY -- "JSON-lines events" --> REC
    CLI -- "frozen candidate only" --> VER
    VER -- "fresh containers per trial" --> PY
    SIG -. "ow check: public key only" .-> CLI
```

Inside the guest, a dependency-free pytest plugin records what pytest **actually** ran. The controller trusts that
stream, validated against strict schemas, rather than any summary the guest prints.

## Isolation, tested from inside

Replays execute other people's test code, so every trial gets a fresh, locked-down container, and each boundary is
verified **from inside the guest** by a probe that tries to break it:

| Boundary | Enforced by | Probe inside the guest |
|:--|:--|:--|
| Network | `--network=none` | TCP connect and DNS lookup fail |
| Source | read-only bind mount; an incident may ask for a writable scratch copy in `/tmp` | writing to the project fails |
| Filesystem | `--read-only` root, 512 MiB `/tmp` tmpfs | writing to `/usr/local` fails; `/tmp` works |
| Privileges | uid 10001, `--cap-drop=ALL`, `no-new-privileges`, seccomp | no capabilities, `NoNewPrivs: 1`, `Seccomp: 2` |
| Resources | 2 CPUs · 1.5 GiB without swap · 128 processes | cgroup `cpu.max`, `memory.max`, `memory.swap.max`, `pids.max` |
| Host data | explicit environment only, no extra mounts | host canary variable absent; symlinks to a host file unreadable; engine socket absent |
| Cleanup | killed by name on timeout, always removed | no container outlives its run |

<details>
<summary><b>All 16 probes, with and without isolation</b></summary>

<br>

The same probe project run with the unsandboxed local runner is the negative control. It shows the probes do catch a
missing boundary.

| Probe | Local, no isolation | Container |
|:--|:--:|:--:|
| network unreachable | ❌ | ✅ |
| DNS does not resolve | ❌ | ✅ |
| project source read-only | ❌ | ✅ |
| root filesystem read-only | ✅ | ✅ |
| `/tmp` writable | ✅ | ✅ |
| runs as the unprivileged guest user | ❌ | ✅ |
| no capabilities remain | ❌ | ✅ |
| privileges cannot be regained | ❌ | ✅ |
| seccomp filter active | ❌ | ✅ |
| process limit enforced | ❌ | ✅ |
| memory limit enforced, no swap | ❌ | ✅ |
| CPU limit enforced | ❌ | ✅ |
| host environment absent | ✅ | ✅ |
| absolute symlink to a host file unreadable | ❌ | ✅ |
| relative symlink out of the project unreadable | ❌ | ✅ |
| container engine socket absent | ❌ | ✅ |

</details>

> [!WARNING]
> The trust model is **reviewed repositories**, not untrusted pull requests. A container shares its host's kernel.
> [ADR 0002](docs/decisions/0002-container-isolation-for-replays.md) lists the known gaps, such as a rootful engine
> and no disk quota on the output mount.

## Quick start

**Requirements:** [uv](https://docs.astral.sh/uv/), Python 3.12, and a Docker-compatible container engine (Docker
Engine, Docker Desktop or OrbStack).

```bash
git clone https://github.com/professor3333/OrderWitness.git
cd OrderWitness
uv sync

# Build a guest image once. This step uses the network; replays never do.
docker build -f images/guest/Containerfile --build-arg LOCK=py312-pytest9.2.txt \
  -t orderwitness-guest:py312-pytest9.2 tests/guests

# Replay the bundled example incident in isolated containers.
uv run ow confirm --project tests/fixtures/projects/env_polluter \
  --incident examples/env_polluter.incident.json \
  --container orderwitness-guest:py312-pytest9.2

# Find the polluter in the captured order, then confirm it. In a ledger, the same search run again resumes
# and pays only for the replays it is missing.
uv run ow search --project tests/fixtures/projects/env_polluter \
  --incident examples/env_polluter.incident.json \
  --container orderwitness-guest:py312-pytest9.2 --ledger runs/ledger.db

uv run ow witness --project tests/fixtures/projects/env_polluter \
  --incident examples/env_polluter.incident.json \
  --polluter test_settings.py::test_enables_feature_flag \
  --container orderwitness-guest:py312-pytest9.2

# Explore a mechanism (unsigned): is the environment key OW_FEATURE_FLAG the reason?
uv run ow verify --project tests/fixtures/projects/env_polluter \
  --incident examples/env_polluter.incident.json \
  --polluter test_settings.py::test_enables_feature_flag \
  --handle env:OW_FEATURE_FLAG --container orderwitness-guest:py312-pytest9.2

# Get a signed verdict: freeze the claim, let the independent verifier replay it, check the signature.
uv run ow-verifier init        # once; ideally under the verifier's own OS account
uv run ow freeze --project tests/fixtures/projects/env_polluter \
  --incident examples/env_polluter.incident.json \
  --polluter test_settings.py::test_enables_feature_flag \
  --handle env:OW_FEATURE_FLAG --container orderwitness-guest:py312-pytest9.2 --out candidate.json
uv run ow-verifier verify --candidate candidate.json \
  --project tests/fixtures/projects/env_polluter --out verdict.json
uv run ow check --verdict verdict.json --candidate candidate.json \
  --public-key ~/.config/orderwitness-verifier/verifier.pub

# Package it for the maintainer, who can read report.md, replay it offline and record a decision.
uv run ow export --verdict verdict.json \
  --public-key ~/.config/orderwitness-verifier/verifier.pub --out env-polluter-bundle
uv run ow replay env-polluter-bundle/manifest.json --project tests/fixtures/projects/env_polluter \
  --public-key ~/.config/orderwitness-verifier/verifier.pub
uv run ow review env-polluter-bundle --decision accepted --reason "reproduced locally"
```

| Command | What it does | Exit `0` | Exit `1` |
|:--|:--|:--|:--|
| `ow collect` | Lists node IDs in pytest's natural order without running them | collection complete | errors or no tests |
| `ow confirm` | Victim alone ×3, then the full captured order ×3 | incident confirmed | not confirmed |
| `ow search` | Narrows the captured order to a 1-minimal failing prefix, one replay per probe; `--strategy ranked` tests static suspects first; `--ledger` pays for each replay in the job ledger and resumes | polluter found | interaction, budget exhausted or not reproducible |
| `ow investigate` | Runs one incident as a ledger job: the references, a ranked search for the polluter, then restores of the keys it writes, chosen by the fixed policy or, when it writes several, by a pinned local model if given; every replay and decision is paid for in the ledger; `--replay` shows a finished job again from its ledger with nothing run | a claim frozen for the verifier | closed without a claim |
| `ow witness` | Victim alone ×3, then polluter → victim ×3 | order witness established | not established |
| `ow verify` | Five arms ×3: alone, pair, restore, sham, transfer. Unsigned, for exploration | mechanism supported | order witness only or inconclusive |
| `ow freeze` | Pins polluter, victim and handle to the source tree digest and the image ID | candidate written | |
| `ow-verifier verify` | Re-checks the tree, runs the five arms with its own seed, signs the verdict | mechanism supported | order witness only, inconclusive or stale |
| `ow check` | Checks a verdict's signature with the verifier's public key alone | authentic | rejected |
| `ow export` | Packages a signed verdict with its candidate, key, report and replay recipe | bundle written | |
| `ow replay` | Checks a bundle, then re-runs its five arms against the same source tree | verdict reproduced | different verdict, or not the verdict's source tree |
| `ow review` | Appends the owner's decision to the bundle's log, or shows the log | recorded | |

Every command exits `2` when input is rejected and `3` when the replay infrastructure fails. Add `--json report.json`
to keep the full per-trial report. `--unsandboxed-local --python PATH` runs replays on your machine instead, for
trusted projects only.

## What works today

| Component | What it guarantees |
|:--|:--|
| **Recorder** | A dependency-free pytest plugin that runs inside the guest. It records the actual order, every phase outcome and a normalized failure signature, and enforces an exact order or refuses to run. Messages are hashed, never exported. Tested in CI under Python 3.8 (pytest 4.6 and 6.2) and 3.12 (pytest 9), and run unchanged on Python 3.6 (pytest 5.2) in a real project. |
| **Container runner** | One fresh, locked-down container per trial, from a locally built image that is never pulled at run time. Killed and removed on timeout, and the image ID is recorded on every receipt. An incident can ask for a writable scratch copy of the source in the run's bounded tmpfs, so tests that write into their working directory work while the source stays read-only. |
| **Local runner** | The same protocol in a fresh local process with a fixed environment, for trusted projects. |
| **Polluter search** | Order-preserving delta debugging over the captured order: chunks, complements, refining granularity, with a cache and a replay budget. Copes with cleaners, reports interactions, and is 1-minimal when it finishes. |
| **Ranked search** | A static `ast` reading of each earlier test (never imported or run) finds environment writes, imported attributes and module globals it changes, one hop into helpers. Predecessors are scored, and the strongest suspect sets are tested first, as recorded hypotheses, before narrowing. On four development incidents it needed 3 replays where plain narrowing needed 7–8. On nine held-out incidents it won twice (3 against 6, 6 against 7) and tied seven times; those nine then informed a revision of the reading. On nineteen fresh held-out incidents the revised ranking won six times (5 against 7, 3 against 4, 6 against 7, 5 against 8, 5 against 8, 3 against 8), tied twelve times and lost once, by one replay, to a suspect that really writes shared state the victim does not use. Ties are state changed inside the code under test. Opt-in: twenty-eight held-out cases cannot show it is better. |
| **Strict classifier** | Every trial is `pass`, `target_fail`, `other_fail` or `invalid` with a typed reason. |
| **Mechanism verifier** | Five arms with a fresh donor per transfer, an inert placebo for the sham, and checks that every intervention was applied at the victim's boundary. Captured values stay in memory. Handles are environment variables (`env:NAME`) or, since [ADR 0011](docs/decisions/0011-module-attribute-handles.md), module attributes holding plain JSON data (`attr:MODULE:QUALNAME`), restored in place. On real repositories, four attribute mechanisms are supported and signed: django-hug, and on held-out incidents declared in advance, terrascan's findings dict, pyMeterBus's debug flag and crom's factory setting. Two development cases are order witnesses; on the held-out sets, near-misses end as order witness only, and a registry of classes fails closed. |
| **Independent verifier** | `ow-verifier`, a separate program with its own Ed25519 key (mode 0600, never overwritten). It re-checks the source tree, draws its own schedule seed, replays all five arms in the candidate's image and signs a verdict that binds the candidate, the tree before and after, every trial and its own identity. `ow check` rejects forged, edited and mismatched verdicts. A test enforces that the controller never imports the verifier's key or signing code. |
| **Evidence bundles** | `ow export` packages a signed verdict with a deterministic Markdown report and a declarative replay recipe. Loading proves every file against its digest and re-derives the report and recipe from the signed verdict, so an edited report or doctored recipe is caught. `ow replay` repeats the arms offline with the verdict's own seed and reports whether it reproduced; `ow review` keeps an append-only log of the owner's decisions. |
| **Job ledger** | A SQLite database in WAL mode that holds every run's budget, lease, attempts and events ([ADR 0012](docs/decisions/0012-job-ledger.md)). Each action's worst case is reserved before it is dispatched, dispatch is recorded before anything starts, and each attempt settles once: committed at its actual cost, released if it never ran, or lost and charged in full. Leases carry fencing tokens, so a worker that lost its lease changes nothing. Events are append-only and numbered without gaps, and the database itself refuses overspending, rewriting history and reopening a closed run. A resumed worker reconciles what was in flight instead of repeating it, so a crash never buys another run; this is tested by killing worker processes mid-run and with a stateful property test. `ow search --ledger` runs a search as a ledger job: each replay is paid for before it starts and its receipt is kept beside the ledger, so the same search run again pays only for what is missing and labels the probes it reused. The witness and the verifier still run their fresh trials outside it. |
| **Tool interface** | What a model decision may say ([ADR 0013](docs/decisions/0013-typed-tool-actions.md)): one strict, tagged object per decision for the blueprint's four tools, a submission and a stop, with every cap enforced. Tests, spans, state and receipts are named only by handles issued for one job, so a node ID, a path or a literal environment key never validates, and sham and transfer cannot be asked for. A registry refuses malformed text, invented actions, bad arguments and unissued handles with typed codes before any handler runs, and caps output at 8 KiB. Seventeen hostile decisions are shown never to reach a handler. The probe and evidence handlers are real: a probe replays the named tests through the job ledger in a fresh guest, restoring one issued handle when asked, and returns only an observation in handles (the outcome, the tests that ran, the normalized failure, whether the restore changed anything), never output, messages, paths or values; evidence shows committed receipts again as a paid read. Scripted decisions run through every layer with each paid action in the ledger once, and replay without paying again. Submit is real too: it accepts a claim only on the job's own receipts (see the job loop). Locate and read are planned. |
| **Model boundary** | One contract for every model ([ADR 0014](docs/decisions/0014-provider-boundary.md)): a provider is pinned to one model and price, counts its prompt's tokens before the call, and reports the tokens used, the finish reason, the request ID and the model that answered. Every call is one decision attempt in the job ledger, reserved at its worst case (the measured prompt, an output cap shrunk to what the run has left, and their price) and dispatched before the provider is called; one call never exceeds the blueprint's 8k profile. A rate limit or overload is retried at most twice inside the same reservation, within the deadline, and then recorded as an outage. Any other failure, or a reply that reports more than was reserved, is charged in full. A reply from another model is paid for and refused. A committed reply is never bought again: a resumed run is answered from the stored reply, including after a worker is killed mid-call. Every commit tests it against a scripted stand-in model. |
| **Local model** | A pinned model ([ADR 0015](docs/decisions/0015-local-inference.md)): GGUF file by size and SHA-256, llama.cpp build, chat template digest, 8k context, temperature 0 and seed, all in the model ID. `llama-server` runs only on checked weights, on a private UNIX socket with no TCP port, offline, fully on the GPU, with a cut environment, and is refused unless it reports the pinned build, template, context and weights. Tokens are counted by the server itself. Each call's schema is narrowed to the job's issued handles, so the grammar cannot put the victim in an order or invent a handle. `ow model-smoke` qualifies a model at this boundary: with the 1.5B on an 8 GB M1, 10/10 replies were accepted and identical on repeat, about 2 s for short prompts and 14 s near the input cap ([results](results/model-smoke/README.md)). The choices themselves are not graded yet. |
| **Job loop** | `ow investigate` drives one incident as one ledger run ([ADR 0016](docs/decisions/0016-job-loop.md), [ADR 0017](docs/decisions/0017-searching-policy.md)). The victim alone and the captured order are checked first; two disagreeing references close the job as inconclusive. The fixed policy then narrows the order to one polluter as ranked search does, one paid pair probe per subset; tests that fail the victim only together end the job as an interaction. On the witnessed pair it restores the environment keys the polluter writes, in the static reading's order, and claims the first that rescues the victim. When the polluter writes several and a pinned local model is given, the model chooses which to restore instead, from a bounded prompt of data (the witnessed pair, the static reading and every observation, never source or output), under a schema that allows only restores of that pair on keys not yet tried, each with a prediction. A claim is accepted only if it cites the job's own receipts of the pair failing and, for a mechanism, of the restore rescuing the victim. Otherwise the witnessed pair is frozen, never an untested mechanism. The job's identity includes the policy version, the model and the prompt digests, so the same job run again resumes, and `--replay` shows it from the ledger with no runner and no model. On thirteen development incidents the fixed policy made thirteen claims, three of them signed mechanisms; the 1.5B model lost one of those ([results](results/job-loop-search/README.md)). |
| **Incident model** | Strict, frozen schemas with provenance labels and an allowlisted test environment that rejects credential-like and reserved names. |
| **Recipes** | Digest-pinned, hash-locked guest images for real projects, with source provenance and no redistributed source. |

## Scope

| Supported | Not supported |
|:--|:--|
| Serial pytest runs on Linux, with the actual failing order | Parallel-worker races, external services |
| One preceding polluter per finding | Multi-test interactions (reported as unresolved) |
| Environment variables, and module attributes holding plain JSON data | Arbitrary object state |
| Reviewed repositories, replayed offline in disposable containers | Untrusted pull requests |

## Roadmap

| | Milestone | Goal | Status |
|:--:|:--|:--|:--|
| ✅ | **0 · Validate** | Reproduce real pairs in full-repository environments | reproduction gate met on two repositories, both with a supported mechanism; maintainer interviews not done |
| 🚧 | **1 · Vertical slice** | Record, replay and verify one environment-variable mechanism end to end | mechanisms supported and signed on eight repositories, six from the pre-registered sample; signing verifier and offline-replayable bundles done; the 1.5B local model pinned and qualified at the decision boundary (ADR 0015); the job loop runs incidents end to end, searching for the polluter before any model call, and its fixed policy's mechanism claims on parse_it, identixone and config-better were verified and signed (ADRs 0016, 0017); a dedicated OS account for the verifier remains |
| 🚧 | **2 · Runtime and retrieval** | Durable job ledger, budgets, crash recovery, code index | job ledger with worst-case reservations, fenced leases and crash reconciliation done (ADR 0012); polluter search runs through it on request; typed tool actions and registry done (ADR 0013); model calls metered through the ledger behind one provider contract (ADR 0014); probe and evidence handlers paid for through it; code index planned |
| 🚧 | **3 · Diagnostic intelligence** | Ranked search baseline, hypothesis-driven probes | order-preserving search and a static ranked baseline with recorded hypotheses done; module-attribute handles (ADR 0011) with four signed mechanisms on real repositories, three of them held out |
| 🚧 | **4 · Reliability and security** | Isolation, offline execution, redaction, signed manifests | container isolation and signed verdicts done |
| ⬜ | **5 · Controlled evaluation** | Paired comparison against strong deterministic baselines | planned |
| ⬜ | **6 · Production integration** | GitHub check, webhook intake, backup and restore | planned |
| 🚧 | **7 · Release** | Clean-machine reproduction, documentation, demo | clean-machine reproduction done on a GitHub-hosted runner (16 of 16 bundles); versioned pre-releases from v0.1.0 (ADR 0018); documentation and demo not done |

<details>
<summary><b>Project layout</b></summary>

```text
src/orderwitness/
├── models/          strict schemas: failure signatures, verdicts, incidents
├── recorder/        in-guest pytest plugin and the controller-side event parser
├── sandbox/         local and container runners, typed receipts
├── probe/           classifier, polluter search, order witness, confirmation, mechanism arms
├── verifier/        the independent verifier: signing key, signed verdicts, ow-verifier
├── bundle/          evidence bundles: replay recipe, review report, offline replay, review log
├── ledger/          the job ledger: budgets, leases, reserved and settled attempts, resumption
├── tools/           what a model decision may say and do: typed actions, handles, registry, handlers
├── providers/       the model contract, the scripted stand-in, model pins and the llama.cpp adapter
├── prompts/         the agent's versioned prompt templates
├── controller/      the job loop: references, the fixed policy, the context pack, stop rules, claims
├── context/         read-only static facts: the shared state each test writes, predecessor ranking
├── curation/        screening dataset candidates: sample, survey, incident drafts, ledger
├── tree.py          source-tree digests, identical to the recipes' shell pipeline
└── cli.py           the ow command
images/guest/        generic guest Containerfile
recipes/             reviewed, hash-locked environments for real projects
benchmark/public/    publishable incident manifests
examples/            a runnable incident for the bundled fixture project
results/             measured results, with no third-party source
docs/                design decisions, case studies, artwork
tests/               unit, integration, container and guest-compatibility suites
```

</details>

## Development

How to propose a change, and the rules results follow, are in [CONTRIBUTING.md](CONTRIBUTING.md).

```bash
uv sync                 # create the environment from uv.lock
uv run pytest           # full suite; container tests skip when no engine is running
uv run ruff check       # lint
uv run ruff format      # format
uv run mypy             # strict type-check

# Run the fixture projects under another guest interpreter:
OW_GUEST_PYTHON=/path/to/python3.8 uv run pytest tests/integration -m "not container"
```

### Checking a local model

The model is not part of the repository. Download the pinned file from its source revision, check its SHA-256, and
run the smoke check, which needs llama.cpp's `llama-server` (build b11960) on the `PATH`:

```bash
curl -fL -o qwen2.5-coder-1.5b-instruct-q4_k_m.gguf \
  https://huggingface.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF/resolve/f86cb2c1fa58255f8052cc32aeede1b7482d4361/qwen2.5-coder-1.5b-instruct-q4_k_m.gguf
uv run ow model-smoke --weights qwen2.5-coder-1.5b-instruct-q4_k_m.gguf --json smoke.json
```

Weights that are not the pinned file exit 2 before anything starts; a server that is not the pinned build exits 3.

### Reproducing the published evidence

`make reproduce` downloads and verifies every upstream source, rebuilds the guest images and replays every published
bundle with the published verifier key pinned. It exits 0 only if every signed verdict is reproduced. Without a
second computer, the hand-started `reproduce` workflow runs the same command on a fresh GitHub-hosted runner
([ADR 0010](docs/decisions/0010-hosted-reproduction-runner.md)). Guides:
[reproducing on a second machine](docs/operations/second-machine.md) and
[running the verifier under its own account](docs/operations/verifier-account.md).

### Releases

Every [release](https://github.com/professor3333/OrderWitness/releases) is a tag `vMAJOR.MINOR.PATCH` on `main`.
Its notes come from the [changelog](CHANGELOG.md). Each release carries:
- the wheel and source distribution;
- a release manifest (the commit, the job policy and prompt digests, the verifier key id);
- an archive of every signed verdict and evidence bundle;
- `SHA256SUMS`.

Every 0.x release is a pre-release; `v1.0.0` waits for the blueprint's release gates
([ADR 0018](docs/decisions/0018-versions-and-releases.md)). To install the CLI from a release:

```bash
uv tool install https://github.com/professor3333/OrderWitness/releases/download/v0.1.0/orderwitness-0.1.0-py3-none-any.whl
ow --version
```

To make a release:
1. Add each change to the changelog's Unreleased section as it lands.
2. In one pull request, bump the version and move Unreleased under it.
3. After that pull request is merged, dry-run the `release` workflow on `main`, then push an annotated tag.

The tag starts the workflow:
- it checks the tag against the version and the changelog;
- it runs every check, then builds the package and installs it in a clean environment;
- the installed CLI runs the demo job and re-checks every signed verdict;
- finally, it publishes the release.

### Screening new repositories

Curators bring up new benchmark incidents with `ow-curate`, following the pre-registered protocol in
[ADR 0008](docs/decisions/0008-pre-registered-screening.md):

```bash
uv run ow-curate sample --seed 20261206 --out sample.json   # verified CSV, seeded order
uv run ow-curate survey workspaces/<project>                 # recipe facts, read as data
uv run ow-curate draft --project workspaces/<project> --container <image> ... --out incident.json
uv run ow confirm --project workspaces/<project> --incident incident.json --container <image>
uv run ow-curate record --sample sample.json --ledger records.jsonl --position N --status ...
uv run ow-curate summary --sample sample.json --ledger records.jsonl
```

CI runs lint, strict type-checking and the full suite on every push and pull request. The suite includes the container
boundary probes, and CI requires a container engine so they can never silently skip. The integration suites run
again under Python 3.8 guests with pytest 6.2 and 4.6. Tests need no API keys and no model weights. CI never downloads
upstream projects. Only the separate `reproduce` workflow does, and only when started by hand.

## Design decisions

| ADR | Decision |
|:--|:--|
| [0001](docs/decisions/0001-dependency-free-in-guest-recorder.md) | The in-guest recorder is a dependency-free pytest plugin that runs under old project interpreters |
| [0002](docs/decisions/0002-container-isolation-for-replays.md) | Replays run in locked-down disposable containers, with the boundary verified from inside, and the known gaps recorded |
| [0003](docs/decisions/0003-five-arm-mechanism-verification.md) | A mechanism verdict rests on five controlled arms: alone, pair, restore, sham and transfer |
| [0004](docs/decisions/0004-order-preserving-polluter-search.md) | Polluter search is order-preserving delta debugging with a replay budget |
| [0005](docs/decisions/0005-independent-signing-verifier.md) | An independent verifier, with its own key, replays every claim and signs the verdict |
| [0006](docs/decisions/0006-evidence-bundles.md) | Evidence bundles derive everything from the signed verdict and replay offline |
| [0007](docs/decisions/0007-ranked-polluter-search.md) | Ranked search tests static suspects first, and stays opt-in until evaluated |
| [0008](docs/decisions/0008-pre-registered-screening.md) | Dataset candidates are screened in a pre-registered order, and every outcome is recorded |
| [0009](docs/decisions/0009-scratch-copy-workspace.md) | Tests can run in a writable scratch copy while the source stays read-only |
| [0010](docs/decisions/0010-hosted-reproduction-runner.md) | A hand-started GitHub-hosted runner reproduces the published evidence |
| [0011](docs/decisions/0011-module-attribute-handles.md) | Module-attribute state handles with JSON values, restored in place |
| [0012](docs/decisions/0012-job-ledger.md) | A SQLite job ledger with worst-case reservations and fenced leases |
| [0013](docs/decisions/0013-typed-tool-actions.md) | Typed tool actions, issued handles and a registry that refuses before dispatch |
| [0014](docs/decisions/0014-provider-boundary.md) | One provider contract, and every model call paid for through the ledger |
| [0015](docs/decisions/0015-local-inference.md) | A pinned local model, served on a private socket, held to a grammar per job |
| [0016](docs/decisions/0016-job-loop.md) | One job, one ledger run: references, a fixed fast path, then one paid decision at a time |
| [0017](docs/decisions/0017-searching-policy.md) | The fixed policy searches for the polluter first; a model only chooses which written key to restore |
| [0018](docs/decisions/0018-versions-and-releases.md) | Semantic versions, tags on main, 0.x pre-releases published from a tag by a checked workflow |

## Data and attribution

Order-dependent pairs come from the iPFlakies dataset by Wang, Chen and Lam
([doi:10.5281/zenodo.6176417](https://doi.org/10.5281/zenodo.6176417)), licensed CC BY 4.0. Third-party project source
is never redistributed: recipes and incidents hold identifiers, digests and dependency locks only. Each recipe's
`source.json` names the upstream license at its revision: LGPL-3.0 (parse_it), AGPL-3.0 (ljson), GPL-3.0 (fissa),
Apache-2.0 (cornice.ext.swagger, terrascan, coinbase-commerce-python, crom, tokendito), BSD-3-Clause (scikit-hep,
easypy, pyMeterBus), MIT (identixone-python, wcraas_common, vcdriver, config-better, chuda, django-hug, authnzerver,
pydbvolve, epsagon-python, metcli, sqs-polling, anonapi, webssh, clashogram, myr-base, limitediterables, multiindex,
knack) and the Unlicense, declared in logx's `pyproject.toml`. [ATTRIBUTION.md](ATTRIBUTION.md) lists every project
with its revision, the dataset notice and the model's license; a test keeps it in step with the recipes.

## Security

See [SECURITY.md](SECURITY.md) to report a vulnerability privately and for the execution trust model.

## License

[Apache-2.0](LICENSE)
