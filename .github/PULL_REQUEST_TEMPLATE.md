## What and why

<!-- What changes, and the reason. Link the issue or ADR it follows. -->

## How it was checked

- [ ] `uv run ruff check` and `uv run ruff format --check`
- [ ] `uv run mypy`
- [ ] `uv run pytest` (say if container or old-guest tests were not run)

## Checklist

- [ ] `CHANGELOG.md` has an entry under Unreleased, or the change needs none
- [ ] A design decision made or reversed has an ADR in `docs/decisions/`
- [ ] Results and docs label their claims, and every number in them was measured
- [ ] No third-party source, logs, images, model weights, secrets or local paths are added
