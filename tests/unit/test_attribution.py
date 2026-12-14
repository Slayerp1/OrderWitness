"""ATTRIBUTION.md credits the dataset, every replayed project at its revision, and the model."""

import json
from pathlib import Path

from orderwitness.curation.ipflakies import ATTRIBUTION as DATASET_NOTICE
from orderwitness.providers.pins import PINS

REPO = Path(__file__).resolve().parents[2]
TEXT = (REPO / "ATTRIBUTION.md").read_text(encoding="utf-8")


def test_every_recipe_is_attributed_at_its_revision_with_its_license() -> None:
    expected = set()
    for path in (REPO / "recipes").glob("*/source.json"):
        source = json.loads(path.read_text())
        assert source["redistributed"] is False, path
        expected.add(
            f"| {path.parent.name} | {source['repository']} | `{source['revision']}` "
            f"| {source['license']} |"
        )
    rows = {line for line in TEXT.splitlines() if line.startswith("| ") and "`" in line}
    assert rows == expected


def test_the_dataset_notice_and_the_model_pin_are_credited() -> None:
    quoted = " ".join(
        line.removeprefix("> ") for line in TEXT.splitlines() if line.startswith("> ")
    )
    assert quoted == DATASET_NOTICE
    for pin in PINS.values():
        assert f"`{pin.revision}`" in TEXT
        assert f"`{pin.gguf_sha256}`" in TEXT
        assert f"licensed {pin.license}" in TEXT
