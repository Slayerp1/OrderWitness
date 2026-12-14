# Contributing to OrderWitness

Thank you for helping. OrderWitness runs other projects' test suites, so its trust model shapes how changes are made:
read the [security policy](SECURITY.md) first. Only reviewed repositories are in scope, and a report is something a
maintainer replays, not a verdict to act on unread.

## Setting up

You need [uv](https://docs.astral.sh/uv/), Python 3.12 and, for the container tests, a Docker-compatible engine.

```bash
uv sync                    # the locked development environment
uv run ruff check          # lint
uv run ruff format         # format
uv run mypy                # strict type-check, of src and tests
uv run pytest              # the suite; container tests skip when no engine is running
```

CI runs the same checks and also requires a container engine, so the container tests never silently skip there. The
integration suites run again under Python 3.8 guests:
`OW_GUEST_PYTHON=/path/to/python3.8 uv run pytest tests/integration -m "not container"`. Tests need no network, no
API keys and no model weights.

## Making a change

- **Start from an issue** for anything beyond a small fix, so the approach can be agreed first.
- **Branch from `main`** as `feature/<name>`, `fix/<name>` or `docs/<name>`, and open one pull request per change.
- **Commit in small steps** that each build and pass the checks, with [Conventional Commits](https://www.conventionalcommits.org/)
  messages: `feat:`, `fix:`, `test:`, `docs:`, `build:`, `ci:`, `refactor:` or `chore:`, with an optional scope
  such as `feat(controller):`. The body says what changed and why.
- **Add the change to [`CHANGELOG.md`](CHANGELOG.md)** under Unreleased, in the section it belongs to.
- **Write an ADR** in [`docs/decisions/`](docs/decisions/) when a change makes or reverses a design decision, and
  link it from the README's decision table.
- **Never edit a prompt version** that a published run used. Add the next version beside it.

`main` is protected: the `ci` check must pass on a branch that is up to date with `main`. A maintainer merges by
fast-forwarding `main` to the reviewed branch, so history stays linear and every commit keeps its author.

## Evidence and results

Results are the product, so they follow stricter rules than code:

- **Label every claim:** `[ACTUAL RESULT]` for a measurement made here, `[ESTIMATED]` for one with stated
  assumptions, `[PROPOSED]` for a design not yet built. Say whether a result is on development or held-out
  incidents.
- **Never write a number that was not measured,** not even as a placeholder. Every timeout, abstention and partial
  finding stays in the denominator.
- **Do not tune anything on held-out incidents.** They are used once, after the change is frozen.
- **Verdicts are signed only by the independent verifier,** on the maintainer's machine, never in CI.

## What may be committed

- Our own code, tests, fixture projects, prompts, recipes, locks, manifests, receipts and redacted results.
- **Never** third-party source, test logs, container images or model weights. Record identifiers instead: repository
  URLs, revisions, node IDs, paths, line ranges and digests. Each upstream project's license at its revision belongs
  in its recipe and in [`ATTRIBUTION.md`](ATTRIBUTION.md).
- **Never** secrets or keys, and no local paths or account names in committed files or lock headers (pass
  `--no-header` to `uv pip compile`).

## Releases

Versions follow Semantic Versioning, and every 0.x release is a pre-release. How a release is made, and what it
carries, is in the README's [Releases](README.md#releases) section and
[ADR 0018](docs/decisions/0018-versions-and-releases.md).

## License

By contributing you agree that your contribution is licensed under the project's [Apache-2.0 license](LICENSE).
