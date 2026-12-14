"""The agent's prompts, versioned: each one is a text file whose digest a job's policy records.

A prompt is changed by adding a new version beside the old one, never by editing a version a
recorded run used, so a published run can always be matched to the exact words it was given.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from importlib import resources

SYSTEM = "system/v2"
TASK = "task/v2"


@dataclass(frozen=True)
class Prompt:
    name: str
    text: str

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()


def load(name: str) -> Prompt:
    """The prompt ``kind/version``, read from this package."""
    kind, _, version = name.partition("/")
    if not kind.isidentifier() or not version.isalnum():
        raise ValueError(f"a prompt is named kind/version, got {name!r}")
    path = resources.files(__package__).joinpath(kind, f"{version}.txt")
    return Prompt(name=name, text=path.read_text(encoding="utf-8"))
