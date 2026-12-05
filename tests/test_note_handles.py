"""Ensure note reads use verified handles."""

import os
from pathlib import Path

import pytest

from brain_cli import store
from brain_cli.settings import Settings


def test_python_index_avoids_pathname_reads(tmp_path, monkeypatch):
    corpus = tmp_path / "notes"
    corpus.mkdir()
    note = corpus / "note.md"
    note.write_text("Ordinary note.\n", encoding="utf-8")

    def reject_path_read(*args, **kwargs):
        raise AssertionError("index attempted to read a note by pathname")

    monkeypatch.setattr(Path, "read_text", reject_path_read)
    assert store.index(Settings(corpus, tmp_path / "index.sqlite3"))["notes"] == 1


def test_python_rejects_a_symlink_before_opening_note_stream(tmp_path, monkeypatch, capsys):
    corpus = tmp_path / "notes"
    corpus.mkdir()
    note = corpus / "note.md"
    note.write_text("Synthetic note.\n", encoding="utf-8")
    (corpus / "target.txt").write_text("Synthetic target.\n", encoding="utf-8")
    original = store.read_note

    def replace_note(*args):
        note.unlink()
        note.symlink_to("target.txt")
        return original(*args)

    def reject_stream(*args, **kwargs):
        raise AssertionError("opened a note stream after the entry changed")

    # Detect either read entry point before it can consume fixture bytes.
    monkeypatch.setattr(Path, "read_text", reject_stream)
    monkeypatch.setattr(os, "fdopen", reject_stream)
    monkeypatch.setattr(store, "read_note", replace_note)
    counts = store.index(Settings(corpus, tmp_path / "index.sqlite3"))
    assert (counts["notes"], counts["skipped"]) == (0, 1)
    assert "note that changed during indexing" in capsys.readouterr().err
