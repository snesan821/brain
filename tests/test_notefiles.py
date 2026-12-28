"""read_note path safety and append-only remember, including concurrent writers."""

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from brain_cli import commands, notefiles, store
from brain_cli.settings import BrainError, Parse, Settings

ROOT = Path(__file__).resolve().parents[1]
# Fake keys are assembled at run time so the source holds no key-shaped text.
FAKE_KEY = "gh" + "p_" + "Q7" * 18
BLOCK = ["-----" + "BEGIN" + " OPENSSH PRIVATE KEY-----", "b3Blbn" + "NzaC1r" + "ZXktdjE" + "AAAAA",
         "-----" + "END" + " OPENSSH PRIVATE KEY-----"]
FENCE = "```"


@pytest.fixture
def notes(tmp_path):
    corpus = tmp_path / "notes"
    (corpus / "sub").mkdir(parents=True)
    (corpus / "a.md").write_text("\n".join(f"line {n}" for n in range(1, 11)) + "\n", encoding="utf-8")
    (corpus / "sub" / "b.markdown").write_text("Decision: kiln stays.\n", encoding="utf-8")
    (corpus / "keys.md").write_text("\n".join(["intro", *BLOCK, f"token {FAKE_KEY} end", "tail"]) + "\n",
                                    encoding="utf-8")
    (corpus / "plain.txt").write_text("not a note\n", encoding="utf-8")
    (tmp_path / "outside.md").write_text("secret outside\n", encoding="utf-8")
    settings = Settings(corpus.resolve(), tmp_path / "index.sqlite3")
    store.index(settings)
    return settings


@pytest.mark.parametrize("value, message", [
    ("../outside.md", "must not contain empty, . or .. parts"),
    ("sub/../../outside.md", "must not contain empty, . or .. parts"),
    ("./a.md", "must not contain empty, . or .. parts"),
    ("sub//b.markdown", "must not contain empty, . or .. parts"),
    ("/etc/passwd.md", "not an absolute path"),
    ("~/notes/a.md", "not an absolute path"),
    ("file:///tmp/a.md", "not an absolute path"),
    ("sub\\b.markdown", "relative to the notes folder"),
    ("a.md\0.md", "relative to the notes folder"),
    ("plain.txt", "must be a Markdown note"),
    ("index.sqlite3", "must be a Markdown note"),
    ("", "relative to the notes folder"),
    ("x" * 1100 + ".md", "relative to the notes folder"),
    ("missing.md", "is not an indexed note"),
])
def test_read_note_rejects_paths_outside_indexed_notes(notes, value, message):
    with pytest.raises(BrainError, match=message):
        notefiles.read_note(notes, value)


def test_read_note_reads_ranges_and_cites(notes):
    note = notefiles.read_note(notes, "a.md:3-4")
    assert (note["line"], note["end"], note["text"], note["lines"], note["clamped"]) == (3, 4, "line 3\nline 4", 10, False)
    assert note["cite"] == "a.md:3"
    assert notefiles.read_note(notes, "a.md", line=9)["text"] == "line 9\nline 10"
    assert notefiles.read_note(notes, "a.md", line=2, end=500)["end"] == 10
    capped = notefiles.read_note(notes, "a.md", line=1, end=10, max_lines=3)
    assert (capped["end"], capped["clamped"]) == (3, True)
    assert notefiles.read_note(notes, "sub/b.markdown")["text"] == "Decision: kiln stays."
    with pytest.raises(BrainError, match="past the end"):
        notefiles.read_note(notes, "a.md", line=11)
    with pytest.raises(BrainError, match="end must be at or after line"):
        notefiles.read_note(notes, "a.md:5-4")


def test_read_note_refuses_symlinks_hard_links_and_swapped_files(notes, tmp_path):
    corpus = notes.corpus
    (corpus / "a.md").unlink()
    (corpus / "a.md").symlink_to(tmp_path / "outside.md")
    with pytest.raises(BrainError, match="symlinks are not allowed"):
        notefiles.read_note(notes, "a.md")
    (corpus / "sub" / "b.markdown").rename(tmp_path / "b.markdown")
    (corpus / "sub").rmdir()
    (corpus / "sub").symlink_to(tmp_path)
    (tmp_path / "b.markdown").write_text("outside through a folder link\n", encoding="utf-8")
    with pytest.raises(BrainError, match="the folder sub is a symlink; symlinks are not allowed"):
        notefiles.read_note(notes, "sub/b.markdown")
    os.link(corpus / "keys.md", tmp_path / "keys-link.md")
    with pytest.raises(BrainError, match="hard links are not allowed"):
        notefiles.read_note(notes, "keys.md")
    os.unlink(tmp_path / "keys-link.md")
    assert notefiles.read_note(notes, "keys.md", line=1, end=1)["text"] == "intro"
    (corpus / "keys.md").rename(corpus / "moved.md")
    (corpus / "keys.md").mkdir()
    with pytest.raises(BrainError, match="only regular note files"):
        notefiles.read_note(notes, "keys.md")
    (corpus / "keys.md").rmdir()
    os.mkfifo(corpus / "keys.md")
    with pytest.raises(BrainError, match="only regular note files"):
        notefiles.read_note(notes, "keys.md")


def test_read_note_redacts_the_whole_note_before_cutting(notes):
    note = notefiles.read_note(notes, "keys.md")
    assert FAKE_KEY not in note["text"] and "b3Blbn" not in note["text"] and note["redacted"] == 4
    middle = notefiles.read_note(notes, "keys.md", line=3, end=3)
    assert middle["text"] == "[redacted]" and middle["redacted"] == 1
    long_line = "w" * (notefiles.MAX_RETURNED_CHARS - 6) + " " + FAKE_KEY
    (notes.corpus / "long.md").write_text(long_line + "\nnext\n", encoding="utf-8")
    store.index(notes)
    cut = notefiles.read_note(notes, "long.md")
    assert cut["clamped"] and len(cut["text"]) <= notefiles.MAX_RETURNED_CHARS and cut["end"] == 1
    assert "gh" + "p_" not in cut["text"] and cut["text"].endswith(" [reda")


def inbox_file(settings):
    return settings.corpus / settings.inbox / f"{datetime.now().astimezone():%Y-%m-%d}.md"


def snapshot(folder):
    return {str(path.relative_to(folder)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(folder.rglob("*")) if path.is_file()}


def test_remember_appends_only_and_is_searchable_at_once(notes):
    before = snapshot(notes.corpus)
    path = inbox_file(notes)
    path.parent.mkdir()
    path.write_bytes(b"# Inbox\n\nEarlier entry without a final newline")
    earlier = hashlib.sha256(path.read_bytes()).hexdigest()
    size = path.stat().st_size
    saved = notefiles.remember(notes, "we chose the zinc roof for the kiln shed", title="Roof", decision=True,
                               tags=["kiln", "build/roof"])
    assert hashlib.sha256(path.read_bytes()[:size]).hexdigest() == earlier
    after = snapshot(notes.corpus)
    assert {name: digest for name, digest in after.items() if name in before} == before
    assert set(after) - set(before) == {f"inbox/{path.name}"}
    lines = path.read_text(encoding="utf-8").split("\n")
    assert saved["file"] == f"inbox/{path.name}" and saved["line"] == 5 and saved["end"] == 7
    assert lines[4].endswith(" Roof") and lines[4].startswith("## ")
    assert lines[5] == "we chose the zinc roof for the kiln shed" and lines[6] == "tags: #kiln #build/roof"
    found = commands.why(notes, "zinc roof")["hits"][0]
    assert found["decision"] and found["file"] == saved["file"] and found["line"] in (5, 6)
    second = notefiles.remember(notes, "plain follow-up about zinc", decision=True)
    assert path.read_text(encoding="utf-8").split("\n")[second["line"]] == "Decision: plain follow-up about zinc"
    assert notefiles.read_note(notes, second["cite"])["text"].startswith("## ")
    assert commands.why(notes, "follow-up zinc")["hits"][0]["decision"]


def test_remember_cleans_redacts_and_validates(notes):
    saved = notefiles.remember(notes, f"\x1b[31mkey {FAKE_KEY}\r\n{FENCE}python\nprint(1)", title="  a\n b ")
    text = inbox_file(notes).read_text(encoding="utf-8")
    assert FAKE_KEY not in text and "\x1b" not in text and saved["redacted"] == 1
    assert text.endswith(f"print(1)\n{FENCE}\n") and " a b\n" in text
    for kwargs, message in [({"text": "  \n "}, "text is empty"), ({"text": "x" * 8001}, "longer than 8000"),
                            ({"text": "x", "tags": ["has space"]}, "tags must be"),
                            ({"text": "x", "tags": ["t"] * 21}, "tags must be"),
                            ({"text": "x", "title": "t" * 201}, "longer than 200")]:
        with pytest.raises(BrainError, match=message):
            notefiles.remember(notes, **kwargs)
    with pytest.raises(BrainError, match="read_only"):
        notefiles.remember(Settings(notes.corpus, notes.database, read_only=True), "x")
    excluded = Settings(notes.corpus, notes.database, parse=Parse(exclude=("inbox/**",)))
    with pytest.raises(BrainError, match="excluded"):
        notefiles.remember(excluded, "x")
    no_markers = Settings(notes.corpus, notes.database, parse=Parse(decision_markers=()))
    with pytest.raises(BrainError, match="decision markers are turned off"):
        notefiles.remember(no_markers, "x", decision=True)


AWS_KEY = "AK" + "IA" + "Q" * 16
OPENAI_KEY = "sk-" + "proj-" + "a1B2" * 6


def test_remember_redacts_titles_and_refuses_key_shaped_tags(notes):
    title = f"deploy {FAKE_KEY} {AWS_KEY} {OPENAI_KEY}"
    saved = notefiles.remember(notes, f"rotate {OPENAI_KEY} today", title=title)
    text = inbox_file(notes).read_text(encoding="utf-8")
    for key in (FAKE_KEY, AWS_KEY, OPENAI_KEY):
        assert key not in text
    assert " deploy [redacted] [redacted] [redacted]\n" in text and saved["redacted"] == 4
    before = inbox_file(notes).read_bytes()
    for tag in (FAKE_KEY, AWS_KEY, OPENAI_KEY, f"build/{FAKE_KEY}"):
        with pytest.raises(BrainError, match="tags must not be key-shaped"):
            notefiles.remember(notes, "should not land", tags=["fine", tag])
    assert inbox_file(notes).read_bytes() == before
    assert notefiles.remember(notes, "a plain entry", tags=["risk-1026-notes", "task-s" + "k-learn-and-the-kiln-packages"])["redacted"] == 0


def test_remember_hides_a_password_that_its_title_names(notes):
    saved = notefiles.remember(notes, "Kiln2026x\nand more", title="Router password:")
    text = inbox_file(notes).read_text(encoding="utf-8")
    assert "Kiln2026x" not in text and "Router password:\n[redacted]\nand more\n" in text and saved["redacted"] == 1


def test_remember_reports_a_day_file_that_is_a_folder(notes):
    inbox_file(notes).mkdir(parents=True)
    with pytest.raises(BrainError, match=r"\d{4}-\d{2}-\d{2}\.md is a folder, not a note file"):
        notefiles.remember(notes, "should not land")


def test_remember_refuses_linked_inbox_and_day_files(notes, tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (notes.corpus / "inbox").symlink_to(outside)
    with pytest.raises(BrainError, match="the folder inbox is a symlink"):
        notefiles.remember(notes, "should not land")
    assert list(outside.iterdir()) == []
    (notes.corpus / "inbox").unlink()
    path = inbox_file(notes)
    path.parent.mkdir()
    (tmp_path / "target.md").write_text("keep me\n", encoding="utf-8")
    path.symlink_to(tmp_path / "target.md")
    with pytest.raises(BrainError, match="symlinks are not allowed"):
        notefiles.remember(notes, "should not land")
    path.unlink()
    os.link(tmp_path / "target.md", path)
    with pytest.raises(BrainError, match="hard links are not allowed"):
        notefiles.remember(notes, "should not land")
    assert (tmp_path / "target.md").read_text(encoding="utf-8") == "keep me\n"


def check_entries(settings, results, count):
    text = inbox_file(settings).read_text(encoding="utf-8")
    lines = text.split("\n")
    bodies = sorted(line for line in lines if line.startswith("entry "))
    assert bodies == sorted(f"entry {n:02d} zebra" for n in range(count)), text
    for result in results:
        assert lines[result["line"] - 1].startswith("## ") and lines[result["line"]].startswith("entry ")
    assert len({result["line"] for result in results}) == count
    assert len(commands.find(settings, "zebra", limit=100)["hits"]) == count


def test_12_concurrent_threads_lose_nothing(notes):
    results, errors = [], []

    def write(number):
        try:
            results.append(notefiles.remember(notes, f"entry {number:02d} zebra"))
        except Exception as error:  # pragma: no cover - reported below
            errors.append(error)

    threads = [threading.Thread(target=write, args=(n,)) for n in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    check_entries(notes, results, 12)


def test_12_concurrent_processes_lose_nothing(notes, tmp_path):
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    base = [sys.executable, "-m", "brain_cli", "--corpus", str(notes.corpus), "--db", str(notes.database), "--json",
            "remember"]
    processes = [subprocess.Popen([*base, f"entry {n:02d} zebra"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  env=env, cwd=tmp_path) for n in range(12)]
    results = []
    for process in processes:
        out, err = process.communicate(timeout=120)
        assert process.returncode == 0, err
        results.append(json.loads(out))
    check_entries(notes, results, 12)


def test_12_concurrent_mcp_calls_lose_nothing(notes, tmp_path):
    pytest.importorskip("mcp")
    import anyio
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters

    env = {"PYTHONPATH": str(ROOT / "src"), "XDG_DATA_HOME": str(tmp_path / "data"),
           "XDG_CONFIG_HOME": str(tmp_path / "config"), "HOME": str(tmp_path)}
    params = StdioServerParameters(command=sys.executable, cwd=str(tmp_path), env=env, args=[
        "-m", "brain_cli", "--corpus", str(notes.corpus), "--db", str(notes.database), "mcp"])

    async def main():
        results = [None] * 12
        async with Client(params) as session:
            async def one(number):
                results[number] = await session.call_tool("remember", {"text": f"entry {number:02d} zebra"})

            async with anyio.create_task_group() as group:
                for number in range(12):
                    group.start_soon(one, number)
        return results

    results = anyio.run(main)
    assert not any(result.is_error for result in results), [result.content for result in results]
    check_entries(notes, [result.structured_content for result in results], 12)


def test_read_note_checks_the_file_again_after_reading(notes, monkeypatch, tmp_path):
    (notes.corpus / "race.md").write_text("Kiln race note.\n", encoding="utf-8")
    store.index(notes)
    read_all = notefiles.read_all

    def link_while_reading(fd, limit):
        data = read_all(fd, limit)
        os.link(notes.corpus / "race.md", tmp_path / "outside-name.md")
        return data

    monkeypatch.setattr(notefiles, "read_all", link_while_reading)
    with pytest.raises(BrainError, match="hard links are not allowed"):
        notefiles.read_note(notes, "race.md")
    os.unlink(tmp_path / "outside-name.md")

    # A note that changes during every read is tried READ_TRIES times, then refused.
    tries = []

    def touch_while_reading(fd, limit):
        data = read_all(fd, limit)
        tries.append(fd)
        os.chmod(notes.corpus / "race.md", 0o600 if len(tries) % 2 else 0o644)
        return data

    monkeypatch.setattr(notefiles, "read_all", touch_while_reading)
    with pytest.raises(BrainError, match="the note changed while it was read"):
        notefiles.read_note(notes, "race.md")
    assert len(tries) == notefiles.READ_TRIES
    # All the tries and the waits between them stay under 300 ms.
    assert notefiles.READ_TRIES * notefiles.SETTLE_SECONDS + sum(notefiles.RETRY_WAITS) < 0.3
    monkeypatch.setattr(notefiles, "read_all", read_all)
    assert notefiles.read_note(notes, "race.md")["text"] == "Kiln race note."


def test_read_note_waits_and_checks_a_just_changed_note_again(notes, monkeypatch, tmp_path):
    (notes.corpus / "fresh.md").write_text("Kiln fresh note.\n", encoding="utf-8")
    store.index(notes)
    (tmp_path / "swap.md").write_text("Swapped in.\n", encoding="utf-8")
    waits = []
    # The clock reads the note's own ctime, so every change looks brand new.
    clock = SimpleNamespace(time_ns=lambda: (notes.corpus / "fresh.md").stat().st_ctime_ns, sleep=waits.append)
    monkeypatch.setattr(notefiles, "time", clock)
    assert notefiles.read_note(notes, "fresh.md")["text"] == "Kiln fresh note."
    assert waits == [notefiles.SETTLE_SECONDS]

    # A rename over the note that was still under way during the first two checks has finished
    # by the third: the open file has no link left, so its text is dropped and the note read again.
    def finish_rename(seconds):
        waits.append(seconds)
        if (tmp_path / "swap.md").exists():
            os.replace(tmp_path / "swap.md", notes.corpus / "fresh.md")

    waits.clear()
    monkeypatch.setattr(clock, "sleep", finish_rename)
    assert notefiles.read_note(notes, "fresh.md")["text"] == "Swapped in."
    assert waits == [notefiles.SETTLE_SECONDS, notefiles.RETRY_WAITS[0], notefiles.SETTLE_SECONDS]

    # Replaced during every wait: refused after READ_TRIES tries, as a note that changed.
    def save_again(seconds):
        waits.append(seconds)
        (tmp_path / "again.md").write_text("Saved again.\n", encoding="utf-8")
        os.replace(tmp_path / "again.md", notes.corpus / "fresh.md")

    waits.clear()
    monkeypatch.setattr(clock, "sleep", save_again)
    with pytest.raises(notefiles.NoteChanged, match="the note changed while it was read"):
        notefiles.read_note(notes, "fresh.md")
    assert waits.count(notefiles.SETTLE_SECONDS) == notefiles.READ_TRIES

    # A note whose ctime is more than a second old is read without the wait.
    waits.clear()
    monkeypatch.setattr(clock, "sleep", waits.append)
    monkeypatch.setattr(clock, "time_ns", lambda: (notes.corpus / "fresh.md").stat().st_ctime_ns + 2 * 10**9)
    assert notefiles.read_note(notes, "fresh.md")["text"] == "Saved again." and waits == []


def test_read_note_waits_only_until_a_change_is_50_ms_old(notes, monkeypatch, tmp_path):
    (notes.corpus / "fresh.md").write_text("Kiln fresh note.\n", encoding="utf-8")
    store.index(notes)
    waits, checks = [], []
    since = {"ns": 0}
    clock = SimpleNamespace(time_ns=lambda: (notes.corpus / "fresh.md").stat().st_ctime_ns + since["ns"], sleep=waits.append)
    monkeypatch.setattr(notefiles, "time", clock)
    verify = notefiles.verify

    def counted(settings, fd, relative):
        checks.append(relative)
        return verify(settings, fd, relative)

    monkeypatch.setattr(notefiles, "verify", counted)
    # Changed 60 ms ago: no sleep, and the third check still runs.
    since["ns"] = 60_000_000
    assert notefiles.read_note(notes, "fresh.md")["text"] == "Kiln fresh note."
    assert waits == [] and len(checks) == 3
    # Changed 20 ms ago: it waits only the other 30 ms.
    since["ns"] = 20_000_000
    assert notefiles.read_note(notes, "fresh.md")["text"] == "Kiln fresh note."
    assert waits == [pytest.approx(0.03)]

    # A save in place during the wait leaves the clean read as it is, but a hard link made
    # during the wait is still refused by the third check.
    since["ns"] = 0

    def save_in_place(seconds):
        (notes.corpus / "fresh.md").write_text("Kiln saved in place.\n", encoding="utf-8")

    monkeypatch.setattr(clock, "sleep", save_in_place)
    assert notefiles.read_note(notes, "fresh.md")["text"] == "Kiln fresh note."

    def link(seconds):
        os.link(notes.corpus / "fresh.md", tmp_path / "outside-name.md")

    monkeypatch.setattr(clock, "sleep", link)
    with pytest.raises(BrainError, match="hard links are not allowed"):
        notefiles.read_note(notes, "fresh.md")


def test_read_note_reads_a_note_saved_in_place_every_10_ms(notes):
    path = notes.corpus / "busy.md"
    path.write_text("Kiln busy save 000000.\n" * 3, encoding="utf-8")
    store.index(notes)
    stop = threading.Event()

    def save():
        number = 0
        while not stop.is_set():
            number += 1
            # The same length each time, so no read lands on a note cut short by the save.
            with open(path, "r+", encoding="utf-8") as note:
                note.write(f"Kiln busy save {number:06}.\n" * 3)
            time.sleep(0.01)

    saver = threading.Thread(target=save)
    saver.start()
    try:
        texts = [notefiles.read_note(notes, "busy.md")["text"] for _ in range(20)]
    finally:
        stop.set()
        saver.join()
    assert all(re.fullmatch(r"Kiln busy save [0-9]{6}\.(?:\nKiln busy save [0-9]{6}\.){2}", text) for text in texts)


def test_read_note_reads_again_a_note_emptied_and_refilled_during_the_wait(notes, monkeypatch):
    path = notes.corpus / "saving.md"
    path.write_text("Kiln full text.\n", encoding="utf-8")
    store.index(notes)
    # The read lands between an editor's truncate and its write, which comes during the first wait.
    path.write_text("", encoding="utf-8")
    waits = []

    def refill(seconds):
        waits.append(seconds)
        if len(waits) == 1:
            path.write_text("Kiln full text.\n", encoding="utf-8")

    monkeypatch.setattr(notefiles, "time", SimpleNamespace(time_ns=lambda: path.stat().st_ctime_ns, sleep=refill))
    assert notefiles.read_note(notes, "saving.md")["text"] == "Kiln full text."
    assert waits == [notefiles.SETTLE_SECONDS, notefiles.RETRY_WAITS[0], notefiles.SETTLE_SECONDS]


def test_read_note_returns_a_fresh_truly_empty_note_as_empty(notes):
    path = notes.corpus / "empty.md"
    path.write_text("Kiln note to empty.\n", encoding="utf-8")
    store.index(notes)
    path.write_text("", encoding="utf-8")
    started = time.monotonic()
    result = notefiles.read_note(notes, "empty.md")
    assert result["text"] == "" and result["lines"] == 1
    assert time.monotonic() - started < 0.3


def test_read_note_says_a_deleted_or_replaced_note_changed(notes, monkeypatch, tmp_path):
    path = notes.corpus / "saved.md"
    path.write_text("Kiln first save.\n", encoding="utf-8")
    store.index(notes)
    fd = os.open(path, os.O_RDONLY)
    try:
        path.unlink()
        with pytest.raises(notefiles.NoteChanged, match="the note changed while it was read"):
            notefiles.verify(notes, fd, "saved.md")
    finally:
        os.close(fd)
    # An editor that saves by renaming a new file over the note, during the read: the read tries
    # again and returns the new text.
    path.write_text("Kiln first save.\n", encoding="utf-8")
    read_all, saves = notefiles.read_all, []

    def save_while_reading(fd, limit):
        data = read_all(fd, limit)
        if not saves:
            saves.append(data)
            (tmp_path / "new.md").write_text("Kiln second save.\n", encoding="utf-8")
            os.replace(tmp_path / "new.md", path)
        return data

    monkeypatch.setattr(notefiles, "read_all", save_while_reading)
    assert notefiles.read_note(notes, "saved.md")["text"] == "Kiln second save."
    assert saves == [b"Kiln first save.\n"]
