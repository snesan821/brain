"""Attacks on brain forget: more than asked, less than asked, two at once, and a crash at every write."""

import errno
import json
import os
import random
import subprocess
import sys
import threading
import time
import unicodedata
from pathlib import Path

import pytest

from brain_cli import cli, forget, keep, notefiles, store
from brain_cli.settings import CHATS, BrainError, Parse, Settings, data_dir

SRC = str(Path(__file__).resolve().parents[1] / "src")


@pytest.fixture
def vault(tmp_path):
    (tmp_path / "notes").mkdir()
    return Settings(tmp_path / "notes", tmp_path / "i.db")


def put(vault, text, name="a.md"):
    path = vault.corpus / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode())
    return path


def gone(vault, *words):
    done = forget.forget(vault, list(words), apply=True)
    assert done["done"]
    return done


def run(vault, *args, stdin="", **more):
    return subprocess.run([sys.executable, "-m", "brain_cli", "--corpus", str(vault.corpus), "--db", str(vault.database), *args], input=stdin,
                          env={**os.environ, "PYTHONPATH": SRC}, text=True, capture_output=True, timeout=60, **more)


# More than asked, or less: note, phrase, what must be left

WRAPPED = "The hedge along the northern fence is two metres high. On Friday Beatrix cuts\nit with the long ladder and the green shears. The gate at the very end is green\nand squeaks."
EXACT = {
    "mixed line ends": ("One.\r\nTwo Beatrix.\r\nThree.\nFour.\rFive.\r\n", "Beatrix", "One.\r\nThree.\nFour.\rFive.\r\n"),
    "byte order mark, no last line end": ("﻿Beatrix came.\nTea.", "Beatrix", "﻿Tea."),
    "bytes that are no UTF-8": (b"caf\xe9 \xff\xfe.\n\nBeatrix.\n\n\xc3\n", "Beatrix", b"caf\xe9 \xff\xfe.\n\n\xc3\n"),
    "short lines without full stops": ("Mia owes 6\nBeatrix owes 5\nTom owes 7\n", "Beatrix", "Mia owes 6\nTom owes 7\n"),
    "a wrapped sentence goes whole": (WRAPPED, "Beatrix", "The hedge along the northern fence is two metres high. The gate at the very end is green\nand squeaks."),
    "a wrapped short line goes whole": ("Keep it.\nBeatrix came\nby on Friday.\nTea.", "Beatrix", "Keep it.\nTea."),
    "an abbreviation ends no sentence": ("Keep. I saw Dr. Beatrix Hart. Tea.", "Beatrix", "Keep. Tea."),
    "a phrase over an abbreviation": ("Keep. I saw Dr. Hart today. Tea.", "Dr. Hart", "Keep. Tea."),
    "quotes behind the full stop": ("He said \"Beatrix came.\" Then we ate.", "Beatrix", "Then we ate."),
    "bold sentence": ("**Beatrix came.** Then we ate.", "Beatrix", "Then we ate."),
    "chinese sentences": ("今天下雨。王小明来了。我们喝茶。", "王小明", "今天下雨。我们喝茶。"),
    "korean particle": ("비가 온다. 김민수가 왔다. 차를 마신다.", "김민수", "비가 온다. 차를 마신다."),
    "a price is not a number": ("It cost 14.99 euros. Room 1499 is mine. Tea.", "1499", "It cost 14.99 euros. Tea."),
    "a list of numbers is not one": ("Steps 1, 2, 3, 4 are done. Code 1234 is old.", "1234", "Steps 1, 2, 3, 4 are done."),
    "digits of a longer number": ("Order 91234. Order 12345. Order 1234.", "1234", "Order 91234. Order 12345."),
    "brackets in a telephone number": ("Tea. Call (0815) 77-12. Milk.", "08157712", "Tea. Milk."),
    "dots in a long number": ("Tea. Call 0815.77.12 now. Milk.", "0815 7712", "Tea. Milk."),
    "a quoted paragraph keeps its mark": ("> Beatrix came. Tea is ready.\n> Milk too.\n", "Beatrix", "> Tea is ready.\n> Milk too.\n"),
    "a quoted line in the middle": ("> Tea.\n> Beatrix came.\n> Milk.\n", "Beatrix", "> Tea.\n> Milk.\n"),
    "a quoted list": ("> - Beatrix\n> - tea\n", "Beatrix", "> - tea\n"),
    "a point under another stays": ("- Beatrix\n  - tea\n- milk\n", "Beatrix", "  - tea\n- milk\n"),
    "a point with a second line": ("1. Ask Beatrix\n   about tea\n2. milk\n", "Beatrix", "2. milk\n"),
    "a comment in code is no heading": ("```\n# Beatrix\nx = 1\n```\nTea.\n", "Beatrix", "```\nx = 1\n```\nTea.\n"),
    "blank lines in code stay": ("```\na\n\nBeatrix\n\nb\n```\n", "Beatrix", "```\na\n\n\nb\n```\n"),
    "a row of a table": ("| a | b |\n|---|---|\n| Beatrix | 1 |\n| Mia | 2 |\n", "Beatrix", "| a | b |\n|---|---|\n| Mia | 2 |\n"),
    "front matter": ("---\ntitle: Tea\nwho: Beatrix\n---\n\nMilk.\n", "Beatrix", "---\ntitle: Tea\n---\n\nMilk.\n"),
    "what hangs on a line of front matter": ("---\nBeatrix:\n  phone: 1\ntitle: Tea\n---\nMilk.\n", "Beatrix", "---\ntitle: Tea\n---\nMilk.\n"),
    "a section, not its neighbours": ("# A\n\nTea.\n\n## Beatrix\n\nx\n\n### y\n\nz\n\n## C\n\nMilk.\n", "Beatrix", "# A\n\nTea.\n\n## C\n\nMilk.\n"),
    "signs of a regular expression": ("Tea (ab+)+$ x. Tea aaa. C++ y. Milk.", "(ab+)+$ x", "Tea aaa. C++ y. Milk."),
    "plus signs": ("I like Rust++ now. I like Rust. Milk.", "Rust++", "I like Rust. Milk."),
    "an accent makes another name": ("Zoë came. Zoe left. Zoë ate.", "Zoe", "Zoë came. Zoë ate."),
    "a vowel sign makes another word": ("रामायण पढ़ो. राम आया. चाय.", "राम", "रामायण पढ़ो. चाय."),
    "an accent written in two characters": ("Tea. Zoë came. Milk.", "Zoë", "Tea. Milk."),
    "an accent searched in two characters": ("Tea. Zoë came. Milk.", "Zoë", "Tea. Milk."),
    "a name over a line end": ("Tea. We met at the Red\nLion on Friday. Milk.", "Red Lion", "Tea. Milk."),
    "a name over a quoted line end": ("> Tea. We met at the Red\n> Lion on Friday. Milk.", "Red Lion", "> Tea. Milk."),
    "a space that does not break": ("Tea. The Red Lion. Milk.", "Red Lion", "Tea. Milk."),
    "bold in the middle of a name": ("Tea. The **Red** Lion. The Red *Lion*. Milk.", "Red Lion", "Tea. Milk."),
    "a link to a file": ("Tea. See [it](Red%20Lion.md). Milk.", "Red Lion", "Tea. Milk."),
    "another apostrophe": ("Tea. O’Brien came. Milk.", "O'Brien", "Tea. Milk."),
    "a soft hyphen": ("Tea. Bea­trix came. Milk.", "Beatrix", "Tea. Milk."),
    "a part before a soft hyphen": ("Bea­trix came. Bea came.", "Bea", "Bea­trix came."),
    "sharp s in capitals": ("Tea. FRAU WEISS came. Milk.", "Frau Weiß", "Tea. Milk."),
    "a comma is no space": ("The colours are red, lion yellow. Milk.", "Red Lion", "The colours are red, lion yellow. Milk."),
    "a dash is no space": ("We came by Red — Lion was shut. Milk.", "Red Lion", "We came by Red — Lion was shut. Milk."),
    "a full stop or quotes around the name": ("Tea. Beatrix came. Milk.", "“Beatrix.”", "Tea. Milk."),
    "two list points are no name": ("- red\n- lion\n", "Red Lion", "- red\n- lion\n"),
    "a heading that is underlined": ("Beatrix\n=======\n\nTea.\n", "Beatrix", "Tea.\n"),
}


@pytest.mark.parametrize("case", EXACT)
def test_exactly_this_goes(vault, case):
    before, phrase, after = EXACT[case]
    path = put(vault, before)
    preview = forget.forget(vault, [phrase])
    done = gone(vault, phrase)
    assert path.read_bytes() == (after if isinstance(after, bytes) else after.encode())
    assert done["left"] == [] and done["removed"] == preview["removed"] and done["changes"] == preview["changes"]


# Folders and files

def test_a_hand_made_heading_in_the_inbox_is_no_entry(vault):
    path = put(vault, "# Inbox\n\nBeatrix came.\n\nTea.\n\n## 10:15 Shed\nIt is Beatrix's.\nRed.\n\n## 11:00\nMilk.\n", "inbox/2027-01-01.md")
    assert gone(vault, "Beatrix")["left"] == []
    assert path.read_text() == "# Inbox\n\nTea.\n\n## 11:00\nMilk.\n"


def test_a_note_with_nothing_else_goes_and_its_neighbour_stays(vault):
    path, other = put(vault, "\n\nBeatrix.\n\n"), put(vault, "", "empty.md")
    assert forget.forget(vault, ["Beatrix"])["changes"][0]["deleted"]
    gone(vault, "Beatrix")
    assert not path.exists() and other.exists()


def test_names_of_files_folders_and_links(vault, tmp_path):
    put(vault, "Tea.\n", "2027-01-02 Red_Lion.md")
    put(vault, "x", "red lion.pdf")
    (vault.corpus / "Red Lion").mkdir()
    (vault.corpus / "shed").symlink_to(tmp_path)
    before = sorted(vault.corpus.rglob("*"))
    done = gone(vault, "Red Lion")
    assert done["left"] == ["2027-01-02 Red_Lion.md (in its name)", "Red Lion (in its name)", "red lion.pdf (in its name)"]
    assert any("1 link" in more for more in done["beyond"]) and sorted(vault.corpus.rglob("*")) == before


def test_notes_that_the_index_leaves_out_and_other_endings(vault):
    hidden = Settings(vault.corpus, vault.database, parse=Parse(exclude=("private/**",)))
    for name in ("private/a.md", "B.MD", "c.markdown", ".hidden/d.md"):
        put(vault, "Beatrix. Tea.", name)
    assert forget.forget(hidden, ["Beatrix"], apply=True)["left"] == []
    assert {path.read_text() for path in vault.corpus.rglob("*") if path.is_file()} == {"Tea."}


@pytest.mark.parametrize("code", ["utf-16", "utf-16-le", "utf-16-be", "cp1252", "utf-8"])
def test_other_files_are_named_whatever_their_encoding(vault, code):
    path = put(vault, ("x" * 3 + " und ZOË kam").encode(code), "scan.txt")
    before = path.read_bytes()
    assert gone(vault, "Zoë")["left"] == ["scan.txt"] and path.read_bytes() == before


def test_a_latin_note_is_named_and_not_harmed(vault):
    path = put(vault, "Zoë came.\n".encode("cp1252"))
    assert gone(vault, "Zoë")["left"] == ["a.md"] and path.read_bytes() == "Zoë came.\n".encode("cp1252")


def test_a_related_word_is_no_false_alarm(vault):
    put(vault, "Apples, bees and a bee.\n\nThe bees sleep. A Red. Lion.\n")
    assert gone(vault, "bee")["left"] == [] and gone(vault, "Red Lion")["left"] == []
    assert "The bees sleep." in (vault.corpus / "a.md").read_text()


def test_the_name_of_the_notes_folder_is_no_false_alarm(tmp_path):
    (tmp_path / "beatrix").mkdir()
    settings = Settings(tmp_path / "beatrix", tmp_path / "i.db")
    put(settings, "Beatrix. Tea.")
    assert gone(settings, "Beatrix")["left"] == []


def test_a_strange_neighbour_does_not_block_it(vault, tmp_path):
    other = put(vault, "Tea.", "other.md")
    (tmp_path / "second.md").hardlink_to(other)
    os.mkfifo(vault.corpus / "pipe.md")
    (vault.corpus / "broken.md").symlink_to("nowhere")
    (vault.corpus / "folder.md").mkdir()
    path = put(vault, "Beatrix. Tea.")
    assert gone(vault, "Beatrix")["left"] == [] and path.read_text() == "Tea."


def test_a_note_over_sixteen_megabytes(vault):
    tea = "Tea is good. " * 8 + "Milk.\n"
    path = put(vault, tea * 170_000 + "Beatrix.\n")
    start = time.monotonic()
    assert gone(vault, "Beatrix")["left"] == [] and path.read_text() == tea * 170_000
    assert time.monotonic() - start < 60


@pytest.mark.parametrize("phrase, text", [("a " * 40 + "b", "a " * 20000), ("x" * 90, "x" * 50000), ("1" * 59 + "2", "1 " * 20000), ("Red Lion", "red  " * 20000), ("a-b-c-d-e", "a-b-c-d-" * 9000)])
def test_no_phrase_makes_it_run_in_circles(vault, phrase, text):
    path = put(vault, text)
    start = time.monotonic()
    gone(vault, phrase)
    assert time.monotonic() - start < 20 and path.read_text() == text


@pytest.mark.parametrize("words", [[], [""], ["ab"], ["--"], ["12"], ["李雷"], ["­­­"], ["Beatrix", "a"]])
def test_too_little_is_refused(vault, words):
    path = put(vault, "Beatrix ab 12 李雷.\n")
    with pytest.raises(BrainError):
        forget.forget(vault, words, apply=True)
    assert path.read_text() == "Beatrix ab 12 李雷.\n"


# Chats

def test_every_part_of_a_reply_goes_and_the_next_question_stays(vault):
    keep.keep(vault, json.dumps([["user", "Beatrix has hens."], ["assistant", "Nice."], ["assistant", "How many hens?"], ["user", "Tea is ready."], ["assistant", "Good."]]), "a")
    gone(vault, "Beatrix")
    text = "".join(path.read_text() for path in (vault.corpus / CHATS).glob("*.md"))
    assert "hens" not in text and "Tea is ready." in text and "Good." in text


def test_the_day_of_a_chat_does_not_take_the_chat(vault):
    keep.keep(vault, "user: Tea is ready.\nuser: The party is on 2027-01-04.", "a", "2027-01-04")
    done = gone(vault, "2027-01-04")
    path, = (vault.corpus / CHATS).glob("2027-01-04-*.md")
    assert "Tea is ready." in path.read_text() and "party" not in path.read_text() and done["left"]


@pytest.mark.parametrize("phrase, again", [("王小明", "我看见王小明了"), ("081577", "It is 0815-77 12 times"), ("081577", "It is 0 8 1 5 7 7"), ("Zoë", "Is Zoë there"), ("0815 77", "It is 081577"), ("O'Brien", "Is O’Brien there")])
def test_a_later_chat_does_not_bring_it_back(vault, phrase, again):
    keep.keep(vault, f"user: {phrase}\nuser: Hi", "a")
    gone(vault, phrase)
    keep.keep(vault, f"user: {again}. Tea is ready.", "b")
    text = "".join(path.read_text() for path in (vault.corpus / CHATS).glob("*.md"))
    assert again not in text and "Tea is ready." in text


# Two at once

def test_eight_processes_forget_eight_names_in_one_note(vault):
    names = ["Beatrix", "Marlow", "Quillon", "Orsolya", "Zebulon", "Ottilie", "Figaro", "Juniper"]
    path = put(vault, "".join(f"{name} came by.\n\nStone {number} stays.\n\n" for number, name in enumerate(names)))
    store.index(vault)
    running = [subprocess.Popen([sys.executable, "-m", "brain_cli", "--corpus", str(vault.corpus), "--db", str(vault.database), "forget", name, "--yes"],
                                env={**os.environ, "PYTHONPATH": SRC}, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for name in names]
    assert [one.wait(120) for one in running] == [0] * 8
    for one in running:
        one.communicate()
    assert path.read_text() == "".join(f"Stone {number} stays.\n\n" for number in range(8)) and not list(vault.corpus.glob(".*"))


def between(monkeypatch, name, act, times=1):
    """Do something right after a step of forget."""
    original, count = getattr(forget, name), [0]

    def step(*args, **more):
        out = original(*args, **more)
        count[0] += 1
        if count[0] <= times:
            act()
        return out
    monkeypatch.setattr(forget, name, step)


def test_an_editor_that_saves_after_the_plan_stops_it(vault, monkeypatch):
    first, path = put(vault, "Beatrix. Bread.", "0.md"), put(vault, "Beatrix. Tea.")
    forget.forget(vault, ["Beatrix"])
    between(monkeypatch, "plan", lambda: path.write_text("Beatrix. Tea. Beatrix is new."))
    with pytest.raises(BrainError, match="nothing was removed"):
        gone(vault, "Beatrix")
    assert path.read_text() == "Beatrix. Tea. Beatrix is new." and first.read_text() == "Beatrix. Bread." and forget.kept_copies(vault) == [] and not list(vault.corpus.glob(".*"))
    with pytest.raises(BrainError, match="look again"):  # and trying again does not take what nobody has seen
        gone(vault, "Beatrix")


def test_a_note_that_appears_after_the_plan_is_named(vault, monkeypatch):
    put(vault, "Beatrix. Tea.")
    between(monkeypatch, "plan", lambda: put(vault, "Beatrix. Milk.", "b.md"))
    assert gone(vault, "Beatrix")["left"] == ["b.md", "index: table chunks"] and (vault.corpus / "b.md").read_text() == "Beatrix. Milk."


def test_a_save_between_the_check_and_the_edit_stops_it(vault, monkeypatch):
    first, second = put(vault, "Beatrix. Tea."), put(vault, "Beatrix. Milk.", "b.md")
    between(monkeypatch, "rewrite", lambda: second.write_text("Beatrix. Milk. New."))
    with pytest.raises(BrainError, match="stopped after 1 of 2"):
        gone(vault, "Beatrix")
    assert first.read_text() == "Tea." and second.read_text() == "Beatrix. Milk. New."
    copies, = forget.kept_copies(vault)
    assert (copies / "a.md").read_text() == "Beatrix. Tea."
    monkeypatch.undo()
    assert gone(vault, "Beatrix")["left"] == [] and second.read_text() == "Milk. New."


def test_remember_during_forget(vault, monkeypatch):
    notefiles.remember(vault, "Beatrix keeps hens.")
    between(monkeypatch, "plan", lambda: notefiles.remember(vault, "The pond is deep."))
    with pytest.raises(BrainError, match="nothing was removed"):
        gone(vault, "Beatrix")
    monkeypatch.undo()
    gone(vault, "Beatrix")
    text = next((vault.corpus / "inbox").glob("*.md")).read_text()
    assert "pond is deep" in text and "Beatrix" not in text


def test_remember_that_waits_for_the_edit_does_not_write_into_the_old_file(vault, monkeypatch):
    notefiles.remember(vault, "Beatrix keeps hens.")
    notefiles.remember(vault, "Milk is white.")
    errors, threads = [], []

    def late():
        def write():
            try:
                notefiles.remember(vault, "The pond is deep.")
            except BrainError as error:
                errors.append(error)
        threads.append(threading.Thread(target=write))
        threads[0].start()
    between(monkeypatch, "copy_aside", late)
    try:
        gone(vault, "Beatrix")
    except BrainError as error:  # the entry came first
        assert "stopped after 0 of 1" in str(error)
    threads[0].join()
    monkeypatch.undo()
    gone(vault, "Beatrix")
    text = next((vault.corpus / "inbox").glob("*.md")).read_text()
    assert ("pond" in text) != bool(errors) and "Milk is white." in text and "Beatrix" not in text


# Copies

def test_the_copies_are_whole_private_and_outside(vault):
    before = "Beatrix.\r\nTea.\n".encode() + b"\xff"
    put(vault, before, "deep/er/a.md")
    copies = Path(gone(vault, "Beatrix")["copies"])
    assert (copies / "deep/er/a.md").read_bytes() == before
    assert copies.is_relative_to(data_dir()) and forget.COPIES in copies.parts and not copies.is_relative_to(vault.corpus)
    assert {path.stat().st_mode & 0o77 for path in [copies, *copies.rglob("*")]} == {0}


def test_nothing_changes_if_the_copy_cannot_be_made(vault, monkeypatch):
    path = put(vault, "Beatrix. Tea.")
    monkeypatch.setattr(forget, "write_whole", lambda *args: (_ for _ in ()).throw(OSError(errno.ENOSPC, "No space left on device")))
    with pytest.raises(OSError):
        gone(vault, "Beatrix")
    assert path.read_text() == "Beatrix. Tea." and not list(vault.corpus.glob(".*"))


def test_copies_never_land_in_the_notes(vault, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(vault.corpus / "data"))
    path = put(vault, "Beatrix. Tea.")
    with pytest.raises(BrainError, match="inside the notes folder"):
        gone(vault, "Beatrix")
    assert path.read_text() == "Beatrix. Tea."


def test_nothing_in_brain_deletes_a_copy(vault, capsys):
    path = put(vault, "Beatrix. Marlow. Tea.")
    base = ["--corpus", str(vault.corpus), "--db", str(vault.database), "forget"]
    assert cli.main([*base, "Beatrix", "--yes"]) == 0
    said, (first,) = capsys.readouterr().out, forget.kept_copies(vault)
    assert str(first) in said and "Any program of yours can read them" in said and "delete that folder yourself" in said
    assert cli.main([*base, "Marlow", "--yes"]) == 0 and "copies from 1 earlier run " in capsys.readouterr().out
    assert {(run / "a.md").read_text() for run in forget.kept_copies(vault)} == {"Beatrix. Marlow. Tea.", "Marlow. Tea."} and path.read_text() == "Tea."
    for gone_flag in ("--empty", "--no-copy", "--cite=a.md:1"):
        with pytest.raises(SystemExit):
            cli.main([*base, "Tea", gone_flag])
    assert path.read_text() == "Tea." and len(forget.kept_copies(vault)) == 2


def test_yes_after_a_look_removes_only_what_was_shown(vault):
    put(vault, "Beatrix. Tea.")
    assert run(vault, "forget", "Beatrix").returncode == 0
    second = put(vault, "Beatrix. Milk.", "b.md")
    refused = run(vault, "forget", "Beatrix", "--yes")
    assert refused.returncode == 1 and "look again" in refused.stderr and "Beatrix" in second.read_text()
    assert "b.md" in run(vault, "forget", "Beatrix").stdout
    done = run(vault, "forget", "Beatrix", "--yes")
    assert done.returncode == 0 and "delete that folder yourself" in done.stdout and second.read_text() == "Milk."


# A crash or a full disk at every write

CRASH = """
import os, sys, errno
from pathlib import Path
from brain_cli import forget
from brain_cli.settings import Settings
root, place, how = Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
count = [0]
def wrap(module, name):
    original = getattr(module, name)
    def step(*args, **more):
        if name != "open" or args[1] & os.O_CREAT:
            count[0] += 1
            if count[0] == place:
                if how == "kill":
                    os._exit(73)
                raise OSError(errno.ENOSPC, "No space left on device")
        return original(*args, **more)
    setattr(module, name, step)
    if original in os.supports_dir_fd:
        os.supports_dir_fd.add(step)
settings = Settings(root / "notes", root / "i.db")
for name in ("replace", "unlink", "rename", "write", "fsync", "open", "mkdir"):
    wrap(os, name)
try:
    forget.forget(settings, ["Beatrix"], apply=True)
except Exception as error:
    print(type(error).__name__, error, flush=True)
    os._exit(74 if count[0] >= place else 75)
os._exit(0 if count[0] >= place else 76)  # 76: it is through, there is no such write
"""


def crashed(tmp_path, place, how):
    root = tmp_path / f"{how}{place}"
    (root / "notes").mkdir(parents=True)
    vault = Settings(root / "notes", root / "i.db")
    old = {"a.md": "Beatrix. Tea.", "b/milk.md": "Milk.", "c.md": "Beatrix.", "d.md": "Bread."}
    for name, text in old.items():
        put(vault, text, name)
    keep.keep(vault, "user: Beatrix has hens.\nassistant: Nice.\nuser: Rain.", "a", "2027-01-04")
    done = subprocess.run([sys.executable, "-c", CRASH, str(root), str(place), how], env={**os.environ, "PYTHONPATH": SRC}, capture_output=True, text=True, timeout=60)
    return vault, done


@pytest.mark.parametrize("how", ["kill", "full"])
def test_a_crash_at_every_write(tmp_path, how):
    place = 0
    while True:
        place += 1
        vault, done = crashed(tmp_path, place, how)
        assert done.returncode in (0, 73, 74, 76), done.stdout + done.stderr
        assert (vault.corpus / "a.md").read_text() in ("Beatrix. Tea.", "Tea.") and (vault.corpus / "d.md").read_text() == "Bread."
        milk = [path.read_text() for path in (vault.corpus / "b").glob("*.md")]
        assert milk == ["Milk."], (place, milk)
        chat, = (vault.corpus / CHATS).glob("*.md")
        assert "Rain." in chat.read_text()
        if not (vault.corpus / "c.md").exists() or (vault.corpus / "a.md").read_text() == "Tea.":  # what is gone has a copy
            assert any((run / "a.md").read_text() == "Beatrix. Tea." and (run / "c.md").read_text() == "Beatrix." for run in forget.kept_copies(vault)), place
        if done.returncode in (73, 74):
            assert "nothing left" not in done.stdout
            again = gone(vault, "Beatrix")
            assert again["left"] == [], (place, again)
        assert (vault.corpus / "a.md").read_text() == "Tea." and not (vault.corpus / "c.md").exists()
        assert not [path for path in vault.corpus.rglob(".brain-*") if path.is_file()]
        assert b"beatrix" not in b"".join(path.read_bytes().lower() for path in [vault.database, *vault.corpus.rglob("*")] if path.is_file())
        if done.returncode == 76:
            break
    assert place > 30


# The property: nothing outside the ranges that the preview names ever changes

PARTS = ["Beatrix", "Red Lion", "red\nlion", "0815 77", "081577", "Zoë", "Zoë", "王小明", "tea", "milk", "Dr.", "x=1", ". ", "! ", "。", ", ", " ", "  \n", "\n", "\n\n", "\r\n", "\r", "\n- ", "\n  ", "\n> ", "\n1. ", "\n# ", "\n## ",
         "\n```\n", "\n~~~\n", "\n| ", " | ", "\n---\n", "user: ", "\n\nassistant: ", "\n\nuser: ", "\n## 10:15 ", "tags: #a", "﻿", " ", "\t", "**", "_", "\\", "\0", "\x85", " ", "é"]
RAW = [b"\xff", b"\xc3", b"\xed\xa0\x80"]


def test_random_calls_never_change_a_byte_outside_the_preview(vault):
    chance = random.Random(int(os.environ.get("FORGET_SEED", 7)))
    names = ["a.md", "b/c.md", "inbox/2027-01-01.md", f"{CHATS}/2027-01-04-abcdef12.md", "other.txt"]
    rounds, changed = int(os.environ.get("FORGET_ROUNDS", 150)), 0
    for number in range(rounds):
        before = {}
        for name in names:
            text = b"".join(chance.choice(RAW) if chance.random() < .02 else chance.choice(PARTS).encode() for _ in range(chance.randrange(60)))
            if name.startswith(CHATS):
                text = b"# 2027-01-04 chat\n\n" + text
            elif chance.random() < .3:
                text = b"---\ntitle: tea\nwho: Beatrix\n---\n" + text
            put(vault, text, name)
            before[name] = text
        words = chance.sample(["Beatrix", "Red Lion", "081577", "Zoë", "王小明", "tea"], chance.randrange(1, 3))
        preview = forget.forget(vault, words)
        assert {name: (vault.corpus / name).read_bytes() for name in names} == before
        done = forget.forget(vault, words, apply=True)
        assert (done["changes"], done["files"], done["removed"]) == (preview["changes"], preview["files"], preview["removed"])
        expected = dict(before)
        for change in preview["changes"]:
            old, out, at = before[change["file"]], b"", 0
            for start, end in change["ranges"]:
                assert at <= start <= end <= len(old)
                out, at = out + old[at:start], end
            assert at == 0 or out + old[at:] != old
            del expected[change["file"]]
            if not change["deleted"]:
                expected[change["file"]] = out + old[at:]
            shown = "\n".join(place["text"] for place in change["places"])
            missing = b"\n".join(old[start:end] for start, end in change["ranges"]).removeprefix(b"\xef\xbb\xbf").decode("utf-8", "replace")  # a file that goes takes its byte order mark along
            assert [part for part in missing.split() if part not in shown and part not in ("#", "2027-01-04", "chat")] == []
            assert (Path(done["copies"]) / change["file"]).read_bytes() == old
            changed += 1
        after = {path.relative_to(vault.corpus).as_posix(): path.read_bytes() for path in vault.corpus.rglob("*") if path.is_file() and path.name != ".lock" and path.name != keep.STATE}
        assert after == expected, (number, words)
        match = forget.compiled(words)
        for name, data in after.items():  # and nothing of it is left without being named
            assert not match.search(unicodedata.normalize("NFC", data.decode("utf-8", "replace"))) or name in done["left"], (number, words, name)
        for name in names:
            (vault.corpus / name).unlink(missing_ok=True)
    assert changed > rounds / 2
