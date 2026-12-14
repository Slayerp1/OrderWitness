"""Prepare a release: check the tag, take its notes from the changelog, write its manifest.

The release workflow runs this before it builds anything, so a tag that does not match the
package version, or a version the changelog does not describe, fails before a release exists.

    uv run python -m orderwitness.release --changelog CHANGELOG.md --notes NOTES.md \\
        --manifest release-manifest.json --public-key results/signed/verifier.pub

It prints ``version=``, ``tag=`` and ``prerelease=`` lines, which a workflow appends to its
step outputs. A tag is ``vMAJOR.MINOR.PATCH`` and nothing else; every 0.x version is a
pre-release, because the blueprint's release gates are not met before 1.0.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from importlib import resources
from pathlib import Path
from typing import Any

from orderwitness import __version__
from orderwitness.bundle.manifest import SCHEMA_VERSION as BUNDLE_SCHEMA_VERSION
from orderwitness.controller.job import POLICY_VERSION
from orderwitness.ledger.schema import SCHEMA_VERSION as LEDGER_SCHEMA_VERSION
from orderwitness.prompts import SYSTEM, TASK, load
from orderwitness.verifier.signing import key_id, load_public_key

TAG = re.compile(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
HEADING = re.compile(r"^## \[(?P<version>[^\]]+)\](?P<rest>.*)$")
LINK_DEFINITION = re.compile(r"^\[(?P<label>[^\]]+)\]: \S")
"""A Markdown link definition; a changelog keeps them after its last section."""


class ReleaseError(Exception):
    """The release cannot be made as asked."""


def tag_for(version: str) -> str:
    """The tag that releases ``version``, refusing anything that is not MAJOR.MINOR.PATCH."""
    tag = f"v{version}"
    if TAG.fullmatch(tag) is None:
        raise ReleaseError(f"version {version!r} is not MAJOR.MINOR.PATCH")
    return tag


def is_prerelease(tag: str) -> bool:
    match = TAG.fullmatch(tag)
    if match is None:
        raise ReleaseError(f"tag {tag!r} is not vMAJOR.MINOR.PATCH")
    return match.group(1) == "0"


def notes(changelog: str, version: str) -> str:
    """The changelog section for ``version``: everything under its heading, up to the next.

    A section also ends where the changelog's link definitions begin. The definitions the
    section refers to follow it, so its reference links still resolve on their own.
    """
    lines = changelog.splitlines()
    start = next(
        (
            index
            for index, line in enumerate(lines)
            if (match := HEADING.match(line)) and match["version"] == version
        ),
        None,
    )
    if start is None:
        raise ReleaseError(f"the changelog has no section for {version}")
    end = next(
        (
            index
            for index in range(start + 1, len(lines))
            if lines[index].startswith("## ") or LINK_DEFINITION.match(lines[index])
        ),
        len(lines),
    )
    body = "\n".join(lines[start + 1 : end]).strip()
    if not body:
        raise ReleaseError(f"the changelog's section for {version} is empty")
    definitions = [
        line
        for line in lines
        if (match := LINK_DEFINITION.match(line)) and f"[{match['label']}]" in body
    ]
    return body + "\n" + ("\n" + "\n".join(definitions) + "\n" if definitions else "")


def prompt_digests() -> dict[str, str]:
    """Every prompt version this package ships, with its digest."""
    root = resources.files("orderwitness.prompts")
    names = sorted(
        f"{kind.name}/{entry.name.removesuffix('.txt')}"
        for kind in root.iterdir()
        if kind.is_dir() and not kind.name.startswith("_")
        for entry in kind.iterdir()
        if entry.name.endswith(".txt")
    )
    return {name: load(name).sha256 for name in names}


def manifest(version: str, tag: str, commit: str, public_key: bytes) -> dict[str, Any]:
    """What a release is: its version and commit, and the versions of what it reads and writes."""
    if re.fullmatch(r"[0-9a-f]{40}", commit) is None:
        raise ReleaseError("the commit must be a full 40-character SHA")
    return {
        "version": version,
        "tag": tag,
        "commit": commit,
        "requires_python": ">=3.12",
        "job_policy_version": POLICY_VERSION,
        "default_prompts": [SYSTEM, TASK],
        "prompts": prompt_digests(),
        "ledger_schema_version": LEDGER_SCHEMA_VERSION,
        "bundle_schema_version": BUNDLE_SCHEMA_VERSION,
        "verifier_key_id": key_id(load_public_key(public_key)),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m orderwitness.release", description=__doc__.split("\n\n")[0]
    )
    parser.add_argument("--tag", help="the tag being released (default: v<package version>)")
    parser.add_argument("--changelog", type=Path, required=True)
    parser.add_argument("--notes", type=Path, required=True, help="where to write the notes")
    parser.add_argument("--manifest", type=Path, help="where to write the release manifest")
    parser.add_argument("--commit", help="the full SHA being released (needed with --manifest)")
    parser.add_argument("--public-key", type=Path, help="the published verifier key")
    args = parser.parse_args(argv)
    try:
        expected = tag_for(__version__)
        tag = args.tag or expected
        if tag != expected:
            raise ReleaseError(f"tag {tag} does not match the package version {__version__}")
        body = notes(args.changelog.read_text(encoding="utf-8"), __version__)
        record = None
        if args.manifest is not None:
            if args.commit is None or args.public_key is None:
                raise ReleaseError("--manifest needs --commit and --public-key")
            record = manifest(__version__, tag, args.commit, args.public_key.read_bytes())
    except (ReleaseError, OSError, ValueError) as error:
        print(f"release: {error}", file=sys.stderr)
        return 1
    args.notes.write_text(body, encoding="utf-8")
    if record is not None and args.manifest is not None:
        args.manifest.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(f"version={__version__}")
    print(f"tag={tag}")
    print(f"prerelease={'true' if is_prerelease(tag) else 'false'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
