"""brain forget: gone from notes, chats, tables, full-text words and free pages, and proved by searching the files."""

import json
import sqlite3
from pathlib import Path

import pytest

from brain_cli import cli, forget, keep, notefiles, store
from brain_cli.settings import CHATS, BrainError, Settings
from test_keep import chat, everything, text_of

GARDEN = """---
title: Garden
owner: Zebulon Hart
---
# Garden

The hedge is 2 m high. Zebulon cuts it on
Fridays, for 20 euros. The gate is green.

- buy soil
- ask ZEBULON about the ladder
  and about his saw
- cut the roses

| who | what |
| --- | --- |
| Zebulon | hedge |
| Mia | roses |

## Zebulon's ideas

A pond.

## Later

A shed.
"""


@pytest.fixture
def notes(tmp_path):
    settings = Settings(tmp_path / "notes", tmp_path / "index" / "index.sqlite3")
    settings.corpus.mkdir()
    (settings.corpus / "garden.md").write_text(GARDEN, encoding="utf-8")
    (settings.corpus / "2026-05-01 ladder.md").write_text("Zebulon came by. He owes me a ladder.\n", encoding="utf-8")
    keep.keep(settings, chat("My neighbour Zebulon sold me three fakes. How do I tell one?", "Compare the seams.", "The roses are red.", "Lovely."), "a", "2027-01-12")
    notefiles.remember(settings, "The red bicycle is from Zebulon. It has 3 gears.")
    notefiles.remember(settings, "The blue bicycle is from Mia.")
    return settings


def test_reaches_a_paragraph_right_behind_the_front_matter(notes):
    (notes.corpus / "vault.md").write_text("---\ntags: x\n---\nMet Beatrix today. Then left.\nBeatrix paid.\n", encoding="utf-8")
    assert forget.forget(notes, ["Beatrix"], apply=True)["left"] == []
    assert (notes.corpus / "vault.md").read_text(encoding="utf-8") == "---\ntags: x\n---\nThen left.\n"


def test_takes_the_thing_out_of_every_place_and_leaves_the_rest(notes):
    assert b"zebulon" in everything(notes.corpus.parent).lower()
    done = forget.forget(notes, ["zebulon"], apply=True)
    assert done["done"] and done["left"] == [] and done["searched"] >= 5
    assert b"zebul" not in everything(notes.corpus.parent).lower()  # files, names of rows, tables, full-text words, free pages
    assert (notes.corpus / "garden.md").read_text(encoding="utf-8").split() == """--- title: Garden --- # Garden The hedge is 2 m high. The gate is green.
        - buy soil - cut the roses | who | what | | --- | --- | | Mia | roses | ## Later A shed.""".split()
    chats = text_of(notes)
    assert "fakes" not in chats and "seams" not in chats and "roses are red" in chats
    inbox = "".join(path.read_text() for path in (notes.corpus / "inbox").glob("*.md"))
    assert "gears" not in inbox and "blue bicycle" in inbox
    assert (notes.corpus / "2026-05-01 ladder.md").read_text() == "He owes me a ladder.\n"


def test_the_index_is_whole_afterwards_and_searches_still_work(notes):
    forget.forget(notes, ["Zebulon"], apply=True)
    with sqlite3.connect(notes.database) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",) and db.execute("PRAGMA freelist_count").fetchone() == (0,)
        db.execute("INSERT INTO search_text(search_text) VALUES ('integrity-check')")
    with store.database(notes) as db:
        assert db.execute("SELECT count(*) FROM search_text WHERE search_text MATCH 'roses'").fetchone()[0] >= 2
    assert store.index(notes)["updated"] == 0


def test_a_free_page_and_an_old_full_text_segment_are_cleaned_too(notes):
    """An index that a tool without secure_delete wrote keeps deleted rows in free pages. Forget clears them."""
    with sqlite3.connect(notes.database) as db:
        db.execute("PRAGMA secure_delete = OFF")
        db.execute("CREATE TABLE extra (body TEXT)")
        db.executemany("INSERT INTO extra VALUES (?)", [("Quillivant was here. " * 50,)] * 40)
        db.commit()
        db.execute("DROP TABLE extra")
        db.commit()
    assert b"Quillivant" in notes.database.read_bytes()
    assert forget.forget(notes, ["Quillivant"], apply=True)["left"] == []
    assert b"Quillivant" not in notes.database.read_bytes()


def test_only_shows_what_would_go_until_it_is_told_to(notes, capsys):
    before = everything(notes.corpus)
    args = ["--corpus", str(notes.corpus), "--db", str(notes.database), "forget", "Zebulon"]
    assert cli.main(args) == 0
    assert "Nothing is removed yet" in capsys.readouterr().out
    assert everything(notes.corpus) == before
    assert cli.main([*args, "--yes"]) == 0
    assert "nothing left there" in capsys.readouterr().out


def test_says_so_when_it_is_still_somewhere(notes, capsys):
    (notes.corpus / "scan.txt").write_text("from zebulon", encoding="utf-8")
    (notes.corpus / "wide.bin").write_bytes("Zebulon".encode("utf-16-le"))
    assert cli.main(["--corpus", str(notes.corpus), "--db", str(notes.database), "--json", "forget", "Zebulon", "--yes"]) == 1
    assert json.loads(capsys.readouterr().out)["left"] == ["scan.txt", "wide.bin"]
    assert (notes.corpus / "scan.txt").read_text() == "from zebulon"  # not Markdown: named, not touched


@pytest.mark.parametrize("phrase, text", [("0815 77", "Call 0815-77 now."), ("081577", "Call 0815 77 now."), ("Red Lion", "At the red_lion inn."), ("Zoë", "ZOË came.")])
def test_other_spellings_count(tmp_path, phrase, text):
    settings = Settings(tmp_path / "notes", tmp_path / "i.sqlite3")
    settings.corpus.mkdir()
    (settings.corpus / "a.md").write_text(f"A kiln. {text} A lamp.\n", encoding="utf-8")
    assert forget.forget(settings, [phrase], apply=True)["left"] == []
    assert (settings.corpus / "a.md").read_text(encoding="utf-8").strip() == "A kiln. A lamp."


def test_a_part_of_a_word_or_a_number_is_another_thing(tmp_path):
    settings = Settings(tmp_path / "notes", tmp_path / "i.sqlite3")
    settings.corpus.mkdir()
    (settings.corpus / "a.md").write_text("Annabel has 14420 bees.\n", encoding="utf-8")
    assert forget.forget(settings, ["Anna", "4420"], apply=True)["places"] == 0
    assert "Annabel has 14420" in (settings.corpus / "a.md").read_text()
    with pytest.raises(BrainError, match="too short"):
        forget.forget(settings, ["a"])


def test_a_chat_that_ends_later_does_not_bring_it_back(notes):
    forget.forget(notes, ["Zebulon"], apply=True)
    keep.keep(notes, chat("Did Zebulon write? My lamp is broken.", "Zebulon is forgotten. Buy a new lamp."), "b", "2027-01-14")
    assert "Zebulon" not in text_of(notes) and "lamp is broken" in text_of(notes)
    assert b"zebulon" not in everything(notes.corpus.parent).lower()
    # The first chat is resumed: only its new messages come in.
    keep.keep(notes, chat("My neighbour Zebulon sold me three fakes. How do I tell one?", "Compare the seams.", "The roses are red.", "Lovely.", "And the tulips?"), "a", "2027-01-15")
    assert "fakes" not in text_of(notes) and "tulips" in text_of(notes)


def test_after_a_week_only_the_past_stays_forgotten(notes, monkeypatch):
    forget.forget(notes, ["Zebulon"], apply=True)
    now = keep.time.time()
    monkeypatch.setattr(keep.time, "time", lambda: now + keep.REMEMBER_FORGETTING + 1)
    keep.keep(notes, chat("Zebulon and I are friends again."), "c", "2027-02-01")
    assert "friends again" in text_of(notes)
    assert json.loads((notes.corpus / CHATS / keep.STATE).read_text())["forgotten"] == []


def test_refuses_hard_links_and_read_only(notes, tmp_path):
    with pytest.raises(BrainError, match="read_only"):
        forget.forget(Settings(notes.corpus, notes.database, read_only=True), ["Zebulon"], apply=True)
    (tmp_path / "outside.md").hardlink_to(notes.corpus / "garden.md")
    with pytest.raises(BrainError, match="hard link"):
        forget.forget(notes, ["Zebulon"], apply=True)
    assert "Zebulon" in Path(tmp_path / "outside.md").read_text()


def test_everything_else_in_a_note_stays_byte_for_byte(tmp_path):
    settings = Settings(tmp_path / "notes", tmp_path / "i.sqlite3")
    settings.corpus.mkdir()
    before = "﻿One.\r\n\r\n\r\n\r\n```py\r\nx = 1\r\n\r\n\r\nowner = 'Zebulon'\r\ny = 2\r\n```\r\n\r\n    indented. Zebulon came. End.\r\n".encode() + b"caf\xe9\r\n"
    (settings.corpus / "a.md").write_bytes(before)
    assert forget.forget(settings, ["Zebulon"], apply=True)["left"] == []
    assert (settings.corpus / "a.md").read_bytes() == before.replace(b"owner = 'Zebulon'\r\n", b"").replace(b" Zebulon came.", b"")


def test_no_assistant_can_reach_it(notes, monkeypatch):
    """Forgetting is a command that a person types: no tool, no word about it, and no setting that brings it back."""
    from brain_cli import mcp_server, settings
    brain = mcp_server.Brain(Settings(notes.corpus, notes.database, tools=("recall", "remember", "sync"), report=({"key": "mcp.tools", "source": "default"},)))
    assert notes.keeps_chats and "forget" not in brain.callable and "forget" not in settings.TOOLS
    assert "forget" not in (mcp_server.instructions(brain.specs, True) + json.dumps([spec[:3] for spec in mcp_server.tool_specs(notes).values()])).lower()
    monkeypatch.setenv("BRAIN_MCP_TOOLS", '["recall", "forget"]')
    assert cli.main(["--corpus", str(notes.corpus), "stats"]) == 2
    skill = Path(__file__).resolve().parents[1] / "skills" / "brain"
    assert not [path for path in skill.rglob("*.md") if "brain forget" in path.read_text(encoding="utf-8")]
