"""What a Mac does with a notes folder: names in two spellings or in other capitals, side files on USB drives, and folders of the drive itself."""

import os
import sys
import unicodedata

import pytest

from brain_cli import commands, notefiles, store
from brain_cli.settings import BrainError, Parse, Settings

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
    assert store.index(notes)["notes"] == 1 and paths(notes) == ["Red Lion.md"]


def test_side_files_leave_an_index_that_already_has_them(notes, monkeypatch):
    (notes.corpus / "a.md").write_text("Kiln.\n")
    (notes.corpus / "._a.md").write_bytes(b"\0\5\x16\7Mac OS X")
    with monkeypatch.context() as older:
        older.setattr(store, "SIDE_FILE", "\0")
        assert store.index(notes)["notes"] == 2
    counts = store.index(notes)
    assert (counts["removed"], counts["unchanged"], paths(notes)) == (1, 1, ["a.md"])


def test_what_macos_keeps_on_a_drive_is_skipped_without_a_warning(notes, capsys):
    (notes.corpus / "a.md").write_text("Red Lion pub.\n\nSecond.\n")
    trash = notes.corpus / ".Trashes"
    trash.mkdir()
    trash.chmod(0o300)
    try:
        assert store.index(notes)["skipped_folders"] == 0 and not capsys.readouterr().err
    finally:
        trash.chmod(0o700)
    (notes.corpus / "sub" / ".Trashes").mkdir(parents=True)
    (notes.corpus / "sub" / ".Trashes" / "b.md").write_text("A folder of the user.\n")
    store.index(notes)
    assert paths(notes) == ["a.md", "sub/.Trashes/b.md"]


def test_an_accented_name_is_found_in_both_spellings(notes):
    (notes.corpus / APART).write_text("Likes zebras.\n\nOther line.\n")
    store.index(notes)
    assert notefiles.read_note(notes, TOGETHER)["file"] == paths(notes)[0]
    with pytest.raises(BrainError, match="not an indexed note"):
        notefiles.read_note(notes, "Zoé Müller.md")


def test_an_excluded_folder_is_excluded_in_both_spellings(notes):
    for spelling in (unicodedata.normalize("NFC", "Privé"), unicodedata.normalize("NFD", "Privé")):
        for pattern in (unicodedata.normalize("NFC", "Privé/**"), unicodedata.normalize("NFD", "Privé/**")):
            assert Parse(exclude=(pattern,)).excluded(f"{spelling}/secret.md")
    assert not Parse(exclude=("Privé/**",)).excluded("Prive/open.md")
    for pattern in ("?.md", "??.md"):  # the second one counted the accent apart in 0.2.0 and still does
        assert Parse(exclude=(pattern,)).excluded(unicodedata.normalize("NFD", "é.md"))


@pytest.mark.parametrize("alike", [True, False])
def test_an_excluded_folder_is_excluded_in_any_case_where_the_disk_takes_both(notes, monkeypatch, alike):
    private = notes.corpus / "Private"
    private.mkdir()
    (private / "a.md").write_text("Kiln.\n")
    if (notes.corpus / "pRIVATE").exists() != alike:  # play the other disk
        real = type(private).lstat

        def lstat(path):
            name = {"pRIVATE": "Private", "A.MD": "a.md"}.get(path.name)
            if name:
                if not alike:
                    raise FileNotFoundError
                path = path.with_name(name)
            return real(path)
        monkeypatch.setattr(type(private), "lstat", lstat)
    settings = Settings(notes.corpus, notes.database, parse=Parse(exclude=("private/**",)))
    assert store.index(settings)["notes"] == (0 if alike else 1)


def test_an_exclude_pattern_that_cannot_ask_the_disk_ignores_case_only_on_a_mac(notes):
    nowhere = notes.corpus / "1" / "2"
    assert Parse(exclude=("Kiln.md",)).excluded("kiln.md", nowhere) == (sys.platform == "darwin")
    assert not Parse(exclude=("Kiln.md",)).excluded("bowl.md", nowhere)


INBOXES = [("Inbox", "inbox"), (unicodedata.normalize("NFD", "Eingänge"), unicodedata.normalize("NFC", "Eingänge"))]


@pytest.mark.parametrize("folder, setting", INBOXES)
def test_remember_uses_the_inbox_that_the_disk_has(tmp_path, folder, setting):
    settings = Settings(tmp_path / "notes", tmp_path / "index.sqlite3", inbox=setting)
    (settings.corpus / folder).mkdir(parents=True)
    if not (settings.corpus / setting).exists():
        pytest.skip("this file system keeps the two names apart")
    saved = notefiles.remember(settings, "We fired the kiln. It took a day.")
    assert saved["file"].startswith(f"{folder}/") and paths(settings) == [saved["file"]]
    assert "fired the kiln" in notefiles.read_note(settings, saved["cite"])["text"]


@pytest.mark.parametrize("folder, setting", INBOXES)
def test_the_inbox_is_spelled_as_the_disk_lists_it(notes, monkeypatch, folder, setting):
    (notes.corpus / folder / "sub").mkdir(parents=True)
    with monkeypatch.context() as alike:
        alike.setattr(os.path, "lexists", lambda path: True)  # a disk on which both names open the folder
        assert notefiles.on_disk(notes.corpus, setting) == folder
    assert notefiles.on_disk(notes.corpus, f"{folder}/sub/new") == f"{folder}/sub/new"


def test_an_inbox_in_a_folder_that_may_not_be_listed_keeps_its_name(notes):
    (notes.corpus / "closed").mkdir()
    (notes.corpus / "closed").chmod(0o300)
    (notes.corpus / "closed" / "inbox").mkdir()
    try:
        assert notefiles.on_disk(notes.corpus, "closed/inbox") == "closed/inbox"
    finally:
        (notes.corpus / "closed").chmod(0o700)


def test_notes_below_a_folder_that_may_not_be_listed(notes):
    if not (hasattr(os, "O_PATH") or hasattr(os, "O_SEARCH")):
        pytest.skip("no way to open such a folder")
    inner = notes.corpus / "closed" / "notes"
    inner.mkdir(parents=True)
    (inner / "a.md").write_text("Kiln.\n")
    (notes.corpus / "closed").chmod(0o300)
    try:
        assert commands.index(Settings(inner, notes.database))["notes"] == 1
    finally:
        (notes.corpus / "closed").chmod(0o700)


def test_a_usb_drive_that_lists_and_reports_a_name_in_two_spellings(notes, monkeypatch):
    (notes.corpus / APART).write_text("Red Lion pub.\n\nSecond.\n")
    store.index(notes)
    real = notefiles.live_path if sys.platform == "darwin" else lambda fd: os.readlink(f"/proc/self/fd/{fd}")
    monkeypatch.setattr(notefiles, "live_path", lambda fd: unicodedata.normalize("NFC", real(fd)))
    monkeypatch.setattr(sys, "platform", "darwin")
    assert "Red Lion" in notefiles.read_note(notes, APART)["text"]
    monkeypatch.setattr(notefiles, "live_path", lambda fd: real(fd) + "x")
    with pytest.raises(BrainError, match="outside the notes folder"):
        notefiles.read_note(notes, APART)
