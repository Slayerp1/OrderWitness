"""A release is refused unless its tag, its version and its changelog agree."""

import json
from pathlib import Path

import pytest

from orderwitness import __version__
from orderwitness.prompts import load
from orderwitness.release import (
    ReleaseError,
    is_prerelease,
    main,
    manifest,
    notes,
    prompt_digests,
    tag_for,
)

REPO = Path(__file__).resolve().parents[2]
PUBLIC_KEY = (REPO / "results" / "signed" / "verifier.pub").read_bytes()
COMMIT = "e76fcf00faf154d9e685dbda86997a60ea7e94ee"
CHANGELOG = """# Changelog

Intro text.

## [Unreleased]

### Added

- Something not released yet.

## [0.2.0] - 2027-01-02

### Fixed

- A fix.

## [0.1.0] - 2026-12-14

### Added

- The first things.

[Unreleased]: https://example.test/compare/v0.2.0...HEAD
[0.2.0]: https://example.test/compare/v0.1.0...v0.2.0
[0.1.0]: https://example.test/releases/tag/v0.1.0
"""


@pytest.mark.parametrize("version", ["0.1", "1.0.0rc1", "01.0.0", "1.0.0-rc.1", "v1.0.0", ""])
def test_only_a_plain_major_minor_patch_version_has_a_tag(version: str) -> None:
    with pytest.raises(ReleaseError, match=r"MAJOR\.MINOR\.PATCH"):
        tag_for(version)


def test_every_0x_tag_is_a_prerelease_and_1x_is_not() -> None:
    assert tag_for("0.1.0") == "v0.1.0"
    assert is_prerelease("v0.1.0")
    assert is_prerelease("v0.12.3")
    assert not is_prerelease("v1.0.0")
    with pytest.raises(ReleaseError):
        is_prerelease("0.1.0")


def test_the_notes_are_one_version_s_section_without_link_definitions() -> None:
    assert notes(CHANGELOG, "0.2.0") == "### Fixed\n\n- A fix.\n"
    assert notes(CHANGELOG, "0.1.0") == "### Added\n\n- The first things.\n"
    assert "not released" in notes(CHANGELOG, "Unreleased")


def test_the_notes_carry_the_link_definitions_they_use() -> None:
    changelog = (
        CHANGELOG.replace("- A fix.", "- A fix ([#7]).") + "[#7]: https://example.test/pull/7\n"
    )
    assert notes(changelog, "0.2.0") == (
        "### Fixed\n\n- A fix ([#7]).\n\n[#7]: https://example.test/pull/7\n"
    )
    assert "[#7]:" not in notes(changelog, "0.1.0")


def test_a_version_the_changelog_does_not_describe_is_refused() -> None:
    with pytest.raises(ReleaseError, match=r"no section for 0\.3\.0"):
        notes(CHANGELOG, "0.3.0")
    with pytest.raises(ReleaseError, match="empty"):
        notes("## [0.3.0] - 2027-02-03\n\n## [0.2.0]\n\n- x\n", "0.3.0")


def test_the_changelog_describes_the_package_version_and_links_its_tag() -> None:
    changelog = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    body = notes(changelog, __version__)
    assert "co-authored-by" not in body.lower()
    link = f"[{__version__}]: https://github.com/professor3333/OrderWitness/releases/tag/v{__version__}"
    assert link in changelog.splitlines()


def test_the_manifest_names_the_commit_the_prompts_and_the_verifier_key() -> None:
    record = manifest("0.1.0", "v0.1.0", COMMIT, PUBLIC_KEY)
    assert record["commit"] == COMMIT
    assert record["verifier_key_id"].startswith("4f921ebf")
    assert {"system/v1", "system/v2", "task/v1", "task/v2"} <= set(record["prompts"])
    for name in record["default_prompts"]:
        assert record["prompts"][name] == load(name).sha256
    assert prompt_digests() == record["prompts"]
    with pytest.raises(ReleaseError, match="full 40-character SHA"):
        manifest("0.1.0", "v0.1.0", COMMIT[:7], PUBLIC_KEY)


def test_main_writes_the_notes_and_manifest_and_prints_step_outputs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(f"## [{__version__}] - 2026-12-14\n\n- Released.\n", encoding="utf-8")
    key = tmp_path / "verifier.pub"
    key.write_bytes(PUBLIC_KEY)
    args = ["--changelog", str(changelog), "--notes", str(tmp_path / "notes.md")]
    extra = ["--manifest", str(tmp_path / "m.json"), "--commit", COMMIT, "--public-key", str(key)]
    assert main([*args, *extra]) == 0
    tag = f"v{__version__}"
    assert capsys.readouterr().out.splitlines() == [
        f"version={__version__}",
        f"tag={tag}",
        f"prerelease={'true' if is_prerelease(tag) else 'false'}",
    ]
    assert (tmp_path / "notes.md").read_text(encoding="utf-8") == "- Released.\n"
    assert json.loads((tmp_path / "m.json").read_text())["tag"] == tag


def test_a_tag_that_is_not_the_package_version_releases_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(f"## [{__version__}]\n\n- Released.\n", encoding="utf-8")
    out = tmp_path / "notes.md"
    assert main(["--tag", "v99.0.0", "--changelog", str(changelog), "--notes", str(out)]) == 1
    assert "does not match the package version" in capsys.readouterr().err
    assert not out.exists()
