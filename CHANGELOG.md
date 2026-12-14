# Changelog

All notable changes to OrderWitness are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). Every 0.x release is a pre-release: the blueprint's
release gates, which v1.0.0 must pass, are not met yet ([ADR 0018](docs/decisions/0018-versions-and-releases.md)).

Results are measured on development or held-out incidents as each linked page says; none is a claim about other
projects.

## [Unreleased]

### Added

- A contributing guide: setting up, making a change, the rules for evidence and results, and what may be committed.
- A pull request template with the project's checks, and issue forms for bug reports and feature requests. Security
  reports are sent to private vulnerability reporting instead.
- `ATTRIBUTION.md`: the iPFlakies dataset notice, every replayed project at its revision with its license, and the
  model's source and license. A unit test keeps it in step with the recipes and the model pin.

### Changed

- The security policy names the supported versions: the latest release and `main`.

## [0.1.0] - 2026-12-14

The first release: everything from the first commit to the searching job loop (pull requests #1–#66).

### Added

#### Recording and replay

- Strict domain models for incidents, failure signatures, receipts and verdicts ([#1]).
- An in-guest pytest recorder that captures the actual order, each phase and the normalized failure signature ([#2]).
  It is tested in CI under old guests (Python 3.8 with pytest 6.2 and 4.6) ([#5]).
- A fresh-process runner with typed receipts, process-group cleanup and bounded output ([#3]). An isolated container
  runner with no network and a read-only source, checked from inside the guest ([#6]). Writable scratch copies
  behind the read-only source ([#29]).
- `ow witness`, the 3×3 order-witness check ([#4]); `ow confirm` and `ow collect` ([#8]); provenance labels and a
  safe per-project test environment ([#9]).

#### Mechanism verification

- Restore, transfer and capture of an environment key at the victim's boundary, with values never leaving the guest
  ([#12]).
- The five-arm mechanism check and `ow verify` ([#13]). Module-attribute state handles, restored in place ([#41]).
- An independent verifier that signs every verdict: `ow freeze`, then `ow-verifier verify`, then `ow check` ([#19]).
- Evidence bundles that a reviewer can replay offline: `ow export`, `ow replay` and `ow review` ([#21]).

#### Search

- `ow search`, order-preserving narrowing to the polluter ([#17]).
- Ranked search, which tests the static reading's suspects first ([#23]). The reading also covers implicit setup and
  `pkg.os.environ` ([#40]).

#### Curation and reproduction

- `ow-curate`, the pre-registered screening of iPFlakies candidates ([#25]).
- `make reproduce` and `ow-verifier doctor` ([#31]). A hand-started reproduction workflow on a clean GitHub-hosted
  runner ([#32]).

#### Agent runtime

- The job ledger: worst-case reservations, fenced leases and crash reconciliation ([#59]). `ow search --ledger`
  ([#60]).
- Typed tool actions, per-job handles, and a registry that refuses a bad action before dispatch ([#61]).
- The model boundary: a provider contract, a scripted stand-in model, and decisions metered through the ledger
  ([#62]). Probe and evidence handlers, paid for through the ledger ([#63]).
- A pinned local model (Qwen2.5-Coder-1.5B-Instruct Q4_K_M on llama.cpp), held to a grammar per job, and
  `ow model-smoke` ([#64]).
- `ow investigate`, which runs one incident as a ledger job ([#65]). Its fixed policy searches for the polluter first,
  and a model only chooses which written key to restore ([#66]).

#### Release

- `release.yml` and `python -m orderwitness.release`. A version tag builds, checks and publishes a GitHub Release,
  with notes taken from this changelog.

### Changed

- The CLI rejects bad input with a concise reason instead of a traceback ([#15]).
- A failing container verifier test says which trials disagreed ([#44]).
- The README leads with the first result and a runnable quick start ([#11]).

### Fixed

- A timed-out container could outlive its run ([#7]). Containers are now created before the timed run, so a timeout
  cannot orphan one ([#35]).
- An unresponsive container engine is reported as an infrastructure failure, not a traceback ([#27]).

### Results

- **Milestone 0.** parse_it ([#10]) and identixone-python ([#16]) were reproduced in their full repositories.
- **Signed mechanisms on eight repositories:** parse_it ([#14], [#20]), identixone-python ([#20]), config-better
  ([#37]), django-hug ([#42]), terrascan and pyMeterBus ([#47]), crom ([#51]) and clashogram ([#57]). Each claim has a
  near-miss control that ends as order witness only. All sixteen verdicts are signed, and each is published as an
  evidence bundle ([#22] and the pull requests above).
- **Screening:** 27 of the first 60 repositories in the pre-registered order became confirmed incidents ([#26],
  [#30], [#34], [#45], [#49], [#53], [#55]).
- **Search:** plain narrowing found a recorded polluter on all four early incidents ([#18]). Ranked search took
  3 replays where plain narrowing took 7–8 ([#24]). On 28 held-out incidents it had 8 wins, 19 ties and 1 loss
  ([#28], [#39], [#46], [#50], [#54], [#56]).
- **Clean-machine reproduction:** every published bundle reproduced on a GitHub-hosted runner, sixteen of sixteen in
  the latest run ([#33], [#36], [#38], [#43], [#48], [#52], [#58]).
- **Job loop, on thirteen development incidents:**
  - The searching fixed policy made thirteen claims. Three are mechanisms, all signed.
  - The 1.5B model lost one of those mechanisms ([#66]).

[Unreleased]: https://github.com/professor3333/OrderWitness/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/professor3333/OrderWitness/releases/tag/v0.1.0
[#1]: https://github.com/professor3333/OrderWitness/pull/1
[#2]: https://github.com/professor3333/OrderWitness/pull/2
[#3]: https://github.com/professor3333/OrderWitness/pull/3
[#4]: https://github.com/professor3333/OrderWitness/pull/4
[#5]: https://github.com/professor3333/OrderWitness/pull/5
[#6]: https://github.com/professor3333/OrderWitness/pull/6
[#7]: https://github.com/professor3333/OrderWitness/pull/7
[#8]: https://github.com/professor3333/OrderWitness/pull/8
[#9]: https://github.com/professor3333/OrderWitness/pull/9
[#10]: https://github.com/professor3333/OrderWitness/pull/10
[#11]: https://github.com/professor3333/OrderWitness/pull/11
[#12]: https://github.com/professor3333/OrderWitness/pull/12
[#13]: https://github.com/professor3333/OrderWitness/pull/13
[#14]: https://github.com/professor3333/OrderWitness/pull/14
[#15]: https://github.com/professor3333/OrderWitness/pull/15
[#16]: https://github.com/professor3333/OrderWitness/pull/16
[#17]: https://github.com/professor3333/OrderWitness/pull/17
[#18]: https://github.com/professor3333/OrderWitness/pull/18
[#19]: https://github.com/professor3333/OrderWitness/pull/19
[#20]: https://github.com/professor3333/OrderWitness/pull/20
[#21]: https://github.com/professor3333/OrderWitness/pull/21
[#22]: https://github.com/professor3333/OrderWitness/pull/22
[#23]: https://github.com/professor3333/OrderWitness/pull/23
[#24]: https://github.com/professor3333/OrderWitness/pull/24
[#25]: https://github.com/professor3333/OrderWitness/pull/25
[#26]: https://github.com/professor3333/OrderWitness/pull/26
[#27]: https://github.com/professor3333/OrderWitness/pull/27
[#28]: https://github.com/professor3333/OrderWitness/pull/28
[#29]: https://github.com/professor3333/OrderWitness/pull/29
[#30]: https://github.com/professor3333/OrderWitness/pull/30
[#31]: https://github.com/professor3333/OrderWitness/pull/31
[#32]: https://github.com/professor3333/OrderWitness/pull/32
[#33]: https://github.com/professor3333/OrderWitness/pull/33
[#34]: https://github.com/professor3333/OrderWitness/pull/34
[#35]: https://github.com/professor3333/OrderWitness/pull/35
[#36]: https://github.com/professor3333/OrderWitness/pull/36
[#37]: https://github.com/professor3333/OrderWitness/pull/37
[#38]: https://github.com/professor3333/OrderWitness/pull/38
[#39]: https://github.com/professor3333/OrderWitness/pull/39
[#40]: https://github.com/professor3333/OrderWitness/pull/40
[#41]: https://github.com/professor3333/OrderWitness/pull/41
[#42]: https://github.com/professor3333/OrderWitness/pull/42
[#43]: https://github.com/professor3333/OrderWitness/pull/43
[#44]: https://github.com/professor3333/OrderWitness/pull/44
[#45]: https://github.com/professor3333/OrderWitness/pull/45
[#46]: https://github.com/professor3333/OrderWitness/pull/46
[#47]: https://github.com/professor3333/OrderWitness/pull/47
[#48]: https://github.com/professor3333/OrderWitness/pull/48
[#49]: https://github.com/professor3333/OrderWitness/pull/49
[#50]: https://github.com/professor3333/OrderWitness/pull/50
[#51]: https://github.com/professor3333/OrderWitness/pull/51
[#52]: https://github.com/professor3333/OrderWitness/pull/52
[#53]: https://github.com/professor3333/OrderWitness/pull/53
[#54]: https://github.com/professor3333/OrderWitness/pull/54
[#55]: https://github.com/professor3333/OrderWitness/pull/55
[#56]: https://github.com/professor3333/OrderWitness/pull/56
[#57]: https://github.com/professor3333/OrderWitness/pull/57
[#58]: https://github.com/professor3333/OrderWitness/pull/58
[#59]: https://github.com/professor3333/OrderWitness/pull/59
[#60]: https://github.com/professor3333/OrderWitness/pull/60
[#61]: https://github.com/professor3333/OrderWitness/pull/61
[#62]: https://github.com/professor3333/OrderWitness/pull/62
[#63]: https://github.com/professor3333/OrderWitness/pull/63
[#64]: https://github.com/professor3333/OrderWitness/pull/64
[#65]: https://github.com/professor3333/OrderWitness/pull/65
[#66]: https://github.com/professor3333/OrderWitness/pull/66
