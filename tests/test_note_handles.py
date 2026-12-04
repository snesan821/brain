"""Ensure note reads use verified handles."""

from pathlib import Path

from brain_cli import store
from brain_cli.settings import Settings

ROOT = Path(__file__).resolve().parents[1]


def test_python_index_avoids_pathname_reads(tmp_path, monkeypatch):
    corpus = tmp_path / "notes"
    corpus.mkdir()
    note = corpus / "note.md"
    note.write_text("Ordinary note.\n", encoding="utf-8")

    def reject_path_read(*args, **kwargs):
        raise AssertionError("index attempted to read a note by pathname")

    monkeypatch.setattr(Path, "read_text", reject_path_read)
    assert store.index(Settings(corpus, tmp_path / "index.sqlite3"))["notes"] == 1


def test_rust_index_avoids_pathname_reads():
    # The baseline check can run on either revision without racing a live filesystem.
    source = (ROOT / "rust" / "src" / "store.rs").read_text(encoding="utf-8")
    assert "fs::read(path)" not in source


def test_python_rejects_a_symlink_before_opening_note_stream(tmp_path, monkeypatch):
    import os

    import pytest

    from brain_cli.settings import BrainError

    corpus = tmp_path / "notes"
    corpus.mkdir()
    note = corpus / "note.md"
    note.write_text("Synthetic note.\n", encoding="utf-8")
    (corpus / "target.txt").write_text("Synthetic target.\n", encoding="utf-8")
    original = store.add_note

    def replace_note(db, folder, name, relative, attrs):
        note.unlink()
        note.symlink_to("target.txt")
        return original(db, folder, name, relative, attrs)

    def reject_stream(*args, **kwargs):
        raise AssertionError("opened a note stream after the entry changed")

    monkeypatch.setattr(os, "fdopen", reject_stream)
    monkeypatch.setattr(store, "add_note", replace_note)
    with pytest.raises(BrainError, match="note changed"):
        store.index(Settings(corpus, tmp_path / "index.sqlite3"))
