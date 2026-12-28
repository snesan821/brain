"""brain forget and brain keep on a Mac: side files on USB drives, tags, folders of the drive itself, and Finder's own data."""

import os
import shutil
import subprocess
import sys
import unicodedata

import pytest

from brain_cli import commands, forget, keep, notefiles, store
from brain_cli.settings import BrainError, Settings

APART = unicodedata.normalize("NFD", "Zoë Müller.md")  # as Finder writes it
TOGETHER = unicodedata.normalize("NFC", APART)  # as a keyboard and an agent do


@pytest.fixture
def notes(tmp_path):
    settings = Settings(tmp_path / "notes", tmp_path / "index" / "index.sqlite3")
    settings.corpus.mkdir()
    return settings


def paths(settings):
    with store.database(settings) as db:
        return [row["path"] for row in db.execute("SELECT path FROM notes ORDER BY path")]


def test_side_files_of_a_usb_drive_are_no_notes(notes):
    (notes.corpus / "Red Lion.md").write_text("Red Lion pub.\n\nSecond.\n")
    (notes.corpus / "._Red Lion.md").write_bytes(b"\0\5\x16\7\0\2\0\0Mac OS X        \0\2Red Lion")
    assert store.index(notes)["notes"] == 1
    shown = forget.forget(notes, ["Red Lion"])
    assert shown["files"] == ["Red Lion.md"]


def test_what_macos_keeps_on_a_drive_does_not_stop_forget(notes, capsys):
    (notes.corpus / "a.md").write_text("Red Lion pub.\n\nSecond.\n")
    trash = notes.corpus / ".Trashes"
    trash.mkdir()
    trash.chmod(0o300)
    try:
        assert store.index(notes)["skipped_folders"] == 0 and not capsys.readouterr().err
        done = forget.forget(notes, ["Red Lion"], apply=True)
    finally:
        trash.chmod(0o700)
    assert done["left"] == [] and any(".Trashes" in more for more in done["beyond"])
    (notes.corpus / "sub" / ".Trashes").mkdir(parents=True)
    (notes.corpus / "sub" / ".Trashes" / "b.md").write_text("A folder of the user.\n")
    store.index(notes)
    assert paths(notes) == ["a.md", "sub/.Trashes/b.md"]


def test_the_snapshot_of_another_index_is_not_searched(notes):
    (notes.corpus / "a.md").write_text("Red Lion pub.\n\nSecond.\n")
    store.index(notes)
    other = notes.database.with_name("other.sqlite3")
    for database in (other, notes.database):
        folder = notes.database.parent / f"{store.snapshot_prefix(database)}abcdefghijkl"
        folder.mkdir()
        (folder / "x.store").write_text("Red Lion pub.")
    assert forget.forget(notes, ["Red Lion"], apply=True)["left"] == []
    assert [folder.name.startswith(store.snapshot_prefix(other)) for folder in notes.database.parent.glob(".brain-fast-*")] == [True]


@pytest.mark.skipif(sys.platform != "darwin", reason="only macOS has these")
def test_forget_keeps_tags_access_rules_and_the_day_a_note_was_made(notes):
    note = notes.corpus / "a.md"
    note.write_text("Red Lion pub.\n\nSecond.\n")
    for name, value in (("user.colour", "green"), ("user.comment", "the Red Lion"), ("user.wide", "Red Lion".encode("utf-16-be").hex())):
        subprocess.run(["xattr", "-w", *(["-x"] if name == "user.wide" else []), name, value, note], check=True)
    subprocess.run(["chmod", "+a", "everyone deny execute", note], check=True)
    os.utime(note, (1_600_000_000, 1_600_000_000))  # sets the day it was made back as well
    os.utime(note)
    forget.forget(notes, ["Red Lion"], apply=True)
    assert note.read_text() == "Second.\n"
    names = subprocess.run(["xattr", note], capture_output=True, text=True, check=True).stdout.split()
    assert "user.colour" in names and not {"user.comment", "user.wide"} & set(names)
    assert "everyone deny execute" in subprocess.run(["ls", "-le", note], capture_output=True, text=True, check=True).stdout
    assert note.stat().st_birthtime == 1_600_000_000 and note.stat().st_mtime > 1_700_000_000


@pytest.mark.skipif(sys.platform != "darwin", reason="only macOS has these")
def test_a_note_that_may_not_be_deleted_stops_forget_and_leaves_nothing_behind(notes):
    note = notes.corpus / "a.md"
    note.write_text("Red Lion pub.\n\nSecond.\n")
    subprocess.run(["chmod", "+a", "everyone deny delete", note], check=True)
    with pytest.raises(BrainError, match="stopped after 0 of 1"):
        forget.forget(notes, ["Red Lion"], apply=True)
    assert [path.name for path in notes.corpus.iterdir()] == ["a.md"] and "Red Lion" in note.read_text()
    subprocess.run(["chmod", "-N", note], check=True)


@pytest.mark.skipif(sys.platform != "darwin", reason="Linux reports the name as it is listed")
def test_a_usb_drive_that_lists_and_reports_a_name_in_two_spellings(notes, monkeypatch):
    (notes.corpus / APART).write_text("Red Lion pub.\n\nSecond.\n")
    store.index(notes)
    real = notefiles.live_path
    monkeypatch.setattr(notefiles, "live_path", lambda fd: unicodedata.normalize("NFC", real(fd)))
    assert "Red Lion" in notefiles.read_note(notes, APART)["text"]
    assert forget.forget(notes, ["Red Lion"], apply=True)["left"] == []


def test_a_name_that_finder_remembers_is_explained(notes, capsys):
    (notes.corpus / "Red Lion.md").write_text("Red Lion pub.\n\nSecond.\n")
    (notes.corpus / ".DS_Store").write_bytes(b"\0\0\0\1Bud1\0\0" + "Red Lion.md".encode("utf-16-be") + b"Iloc")
    done = forget.forget(notes, ["Red Lion"], apply=True)
    forget.display(done, str, str)
    assert done["left"] == [".DS_Store", "Red Lion.md (in its name)"] and "Finder keeps names" in capsys.readouterr().out


def test_the_hook_finds_uvx_without_the_path_of_a_terminal(notes, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: {"uvx": "/opt/homebrew/bin/uvx"}.get(name))
    settings = commands.resolve_settings(type("Args", (), {"corpus": str(notes.corpus)})())
    command = keep.hook(settings)["hooks"]["SessionEnd"][0]["hooks"][0]["command"]
    assert command.startswith("/opt/homebrew/bin/uvx --from ")


def test_the_copies_of_two_names_that_differ_only_in_case_are_both_there(notes, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    forget.own_folder(notes).mkdir(parents=True)
    folder = forget.copy_aside(notes, [forget.Change("Pub.md", [], b"one", None, [], []), forget.Change("pub.md", [], b"two", None, [], [])])
    assert sorted(path.read_bytes() for path in folder.iterdir()) == [b"one", b"two"]


@pytest.mark.parametrize("folder, setting", [("Inbox", "inbox"), (unicodedata.normalize("NFD", "Eingänge"), "Eingänge")])
def test_forget_takes_the_whole_entry_from_an_inbox_that_the_disk_spells_its_own_way(tmp_path, monkeypatch, folder, setting):
    settings = Settings(tmp_path / "notes", tmp_path / "index.sqlite3", inbox=setting)
    (settings.corpus / folder).mkdir(parents=True)
    if not (settings.corpus / setting).exists():
        pytest.skip("this file system keeps the two names apart")
    notefiles.remember(settings, "We fired the kiln. It took a day.")
    assert forget.forget(settings, ["kiln"], apply=True)["left"] == []
    assert not list((settings.corpus / folder).iterdir())
