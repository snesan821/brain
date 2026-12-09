import sqlite3

import pytest

from brain_cli import hybrid, search, store
from brain_cli.settings import BrainError, Settings


def test_reciprocal_rank_fusion_prefers_shared_document_and_passage():
    def hit(file, line):
        return {"file": file, "line": line, "score": 1}

    lexical = [hit("lexical.md", 1), hit("shared.md", 2), hit("shared.md", 5)]
    semantic = [hit("semantic.md", 1), hit("shared.md", 5)]
    results = search.fuse(lexical, semantic, 3)
    assert [item["file"] for item in results] == ["shared.md", "lexical.md", "semantic.md"]
    assert results[0]["line"] == 5
    assert results[0]["score"] == round(2 / 14, 6)
    assert search.fuse([], [], 10) == []
    assert len(search.fuse(lexical, [], 1)) == 1


def test_index_preserves_vectors_on_noop_and_clears_edited_passages(tmp_path):
    corpus = tmp_path / "notes"
    corpus.mkdir()
    note = corpus / "one.md"
    note.write_text("The original text.\n", encoding="utf-8")
    settings = Settings(corpus, tmp_path / "index.sqlite3")
    store.index(settings)
    with store.database(settings, write=True) as db:
        db.execute("INSERT INTO vectors SELECT id, ?, ? FROM chunks", (hybrid.MODEL, b"fake"))
    store.index(settings)
    with store.database(settings) as db:
        assert hybrid.embedding_status(db)["embedded"] == 1
    note.write_text("The updated text.\n", encoding="utf-8")
    store.index(settings)
    with store.database(settings) as db:
        assert hybrid.embedding_status(db)["pending"] == 1
        assert db.execute("SELECT count(*) FROM vectors").fetchone()[0] == 0


def test_index_rolls_back_if_writing_a_note_fails(tmp_path, monkeypatch):
    corpus = tmp_path / "notes"
    corpus.mkdir()
    note = corpus / "one.md"
    note.write_text("Preserve this indexed paragraph.\n", encoding="utf-8")
    settings = Settings(corpus, tmp_path / "index.sqlite3")
    store.index(settings)
    note.write_text("This edit should roll back.\n", encoding="utf-8")
    other = corpus / "two.md"
    other.write_text("This file fails to store.\n", encoding="utf-8")
    original = store.add_note

    def fail_on_other(db, name, relative, attrs, lines, parse):
        if name == other.name:
            raise sqlite3.OperationalError("simulated write failure")
        return original(db, name, relative, attrs, lines, parse)

    monkeypatch.setattr(store, "add_note", fail_on_other)
    with pytest.raises(sqlite3.OperationalError):
        store.index(settings)
    with store.database(settings) as db:
        assert store.stats(db)["notes"] == 1
        assert search.lexical(db, "preserve", 10)
        assert not search.lexical(db, "edit", 10)

def test_index_keeps_other_edits_if_a_note_disappears(tmp_path, monkeypatch, capsys):
    corpus = tmp_path / "notes"
    corpus.mkdir()
    edited = corpus / "one.md"
    edited.write_text("Original paragraph.\n", encoding="utf-8")
    other = corpus / "two.md"
    other.write_text("Text from the note being removed.\n", encoding="utf-8")
    settings = Settings(corpus, tmp_path / "index.sqlite3")
    store.index(settings)
    edited.write_text("Revised paragraph.\n", encoding="utf-8")
    other.write_text("An edit before removal.\n", encoding="utf-8")
    original = store.read_note

    def remove_during_read(folder, name, attrs):
        if name == other.name:
            other.unlink()
        return original(folder, name, attrs)

    monkeypatch.setattr(store, "read_note", remove_during_read)
    counts = store.index(settings)
    assert (counts["updated"], counts["removed"], counts["notes"]) == (1, 1, 1)
    assert "note vanished during indexing" in capsys.readouterr().err
    with store.database(settings) as db:
        assert search.lexical(db, "revised", 10)
        assert not search.lexical(db, "original removal", 10)


def test_model_cache_is_per_user(monkeypatch, tmp_path):
    from brain_cli.settings import model_cache_dir

    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    assert model_cache_dir() == tmp_path / "cache" / "brain" / "models"
    monkeypatch.delenv("XDG_CACHE_HOME")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert model_cache_dir() == tmp_path / ".cache" / "brain" / "models"
