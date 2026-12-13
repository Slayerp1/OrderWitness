"""Receipts on disk: written whole before their digest is returned, and refused when damaged."""

from pathlib import Path

import pytest

from orderwitness.ledger.durable import DurableStore, ReceiptStoreError
from orderwitness.ledger.records import digest
from orderwitness.models.base import StrictModel


class Note(StrictModel):
    text: str
    count: int


def test_a_receipt_reads_back_with_the_digest_of_its_stored_text(tmp_path: Path) -> None:
    store = DurableStore(tmp_path / "notes", Note)
    note = Note(text="one", count=1)
    stored = store.put("run/probe/0", note)
    assert store.get("run/probe/0") == (stored, note)
    assert stored == digest(store.path("run/probe/0").read_text(encoding="utf-8"))
    assert not list((tmp_path / "notes").glob("*.tmp"))


def test_each_key_has_its_own_file_named_by_the_key_digest(tmp_path: Path) -> None:
    store = DurableStore(tmp_path, Note)
    store.put("a", Note(text="a", count=1))
    store.put("b", Note(text="b", count=2))
    assert store.path("a").name == f"{digest('a')}.json"
    assert store.get("b") is not None
    assert store.get("c") is None


def test_a_damaged_receipt_is_refused_rather_than_read(tmp_path: Path) -> None:
    store = DurableStore(tmp_path, Note)
    store.put("a", Note(text="a", count=1))
    store.path("a").write_text('{"text": "a", "count": "1"}', encoding="utf-8")
    with pytest.raises(ReceiptStoreError, match="does not parse"):
        store.get("a")
    store.path("a").write_text("{", encoding="utf-8")
    with pytest.raises(ReceiptStoreError, match="does not parse"):
        store.get("a")
