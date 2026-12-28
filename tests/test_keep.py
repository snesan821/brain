"""brain keep: chats go into the notes by themselves, dated and marked, without their secrets; and nothing changes for who never uses it."""

import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from brain_cli import cli, confide, keep, mcp_server, notefiles, recall, store
from brain_cli.settings import CHATS, BrainError, Settings

ROOT = Path(__file__).resolve().parents[1]
SETS = ROOT / "tests" / "data"


@pytest.fixture
def notes(tmp_path):
    (tmp_path / "notes").mkdir()
    return Settings(tmp_path / "notes", tmp_path / "index.sqlite3")


def text_of(settings):
    return "\n".join(path.read_text(encoding="utf-8") for path in sorted((settings.corpus / CHATS).glob("*.md")))


def chat(*turns):
    return json.dumps([{"role": "user" if number % 2 == 0 else "assistant", "content": words} for number, words in enumerate(turns)])


# Transcripts

def claude_line(kind, content, stamp="2027-01-04T18:00:00Z", **more):
    return json.dumps({"type": kind, "message": {"role": kind, "content": content}, "timestamp": stamp, "sessionId": "abc", "uuid": "u", **more})


CLAUDE = "\n".join([
    json.dumps({"type": "summary", "summary": "Older chat"}),
    claude_line("user", "<command-name>/clear</command-name>"),
    claude_line("user", "Caveat: made by the program", isMeta=True),
    claude_line("user", "My boat is called Marlow.<system-reminder>Be terse.</system-reminder>"),
    claude_line("assistant", [{"type": "thinking", "thinking": "inner thought"}, {"type": "text", "text": "Nice name."},
                              {"type": "tool_use", "id": "t", "name": "Bash", "input": {"command": "cat wages.txt"}}]),
    claude_line("user", [{"type": "tool_result", "tool_use_id": "t", "content": "wages of everybody"}]),
    claude_line("assistant", "a helper talks", isSidechain=True),
    json.dumps({"type": "api-request-blob", "sessionId": "abc", "message": {"role": "user", "content": [{"type": "text", "text": "a logged request"}]}}),
    claude_line("assistant", [{"type": "text", "text": "She is a fine boat."}], stamp="2027-01-05T18:00:00Z"),
])


def test_claude_code_transcript_gives_only_what_the_two_said():
    messages, session = keep.read(CLAUDE + '\n{"type": "user", "mess')  # the last line is still being written
    assert session == "abc"
    assert [(who, words) for who, words, _ in messages] == [
        ("user", "My boat is called Marlow."), ("assistant", "Nice name."), ("assistant", "She is a fine boat.")]
    assert [day for *_, day in messages] == ["2027-01-04", "2027-01-04", "2027-01-05"]


@pytest.mark.parametrize("text", [
    json.dumps([{"role": "user", "content": "Hi there"}, {"role": "assistant", "content": [{"type": "text", "text": "Hello"}]}]),
    json.dumps({"messages": [{"role": "user", "content": "Hi there"}, {"role": "assistant", "content": "Hello"}]}),
    json.dumps([["user", "Hi there"], ["assistant", "Hello"]]),
    '{"role": "user", "content": "Hi there"}\n{"role": "assistant", "content": "Hello"}\n',
    "User: Hi there\nAssistant: Hello\n",
])
def test_every_known_shape_of_a_transcript(text):
    assert [(who, words) for who, words, _ in keep.read(text)[0]] == [("user", "Hi there"), ("assistant", "Hello")]


def test_the_hook_keeps_a_session_and_a_resumed_one_adds_only_what_is_new(tmp_path, monkeypatch):
    (tmp_path / "notes").mkdir()
    transcript = tmp_path / "abc.jsonl"
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "TZ": "UTC"}

    def end():
        told = json.dumps({"session_id": "abc", "transcript_path": str(transcript), "hook_event_name": "SessionEnd", "reason": "other"})
        done = subprocess.run([sys.executable, "-m", "brain_cli", "--corpus", str(tmp_path / "notes"), "--db", str(tmp_path / "i.sqlite3"), "--json",
                               "keep", "--hook"], input=told, env=env, capture_output=True, text=True, cwd=tmp_path)
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)

    assert end()["files"] == []  # ended before its first message: there is no transcript, and that is no error
    transcript.write_text(CLAUDE, encoding="utf-8")
    first = end()
    assert first["kept"] == 3 and [file[:22] for file in first["files"]] == [f"{CHATS}/2027-01-04", f"{CHATS}/2027-01-05"]
    before = {path.name: path.read_bytes() for path in (tmp_path / "notes" / CHATS).glob("*.md")}
    assert end()["messages"] == 0
    assert {path.name: path.read_bytes() for path in (tmp_path / "notes" / CHATS).glob("*.md")} == before
    with transcript.open("a", encoding="utf-8") as out:
        out.write("\n" + claude_line("user", "Marlow is sold.", stamp="2027-01-05T19:00:00Z") + "\n")
    assert end()["kept"] == 1
    kept = text_of(Settings(tmp_path / "notes", tmp_path / "i.sqlite3"))
    assert kept.count("My boat is called Marlow.") == 1 and kept.count("Marlow is sold.") == 1
    for never in ("inner thought", "wages", "a helper talks", "Be terse", "Caveat", "logged request"):
        assert never not in kept


def test_setup_prints_a_hook_and_edits_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home" / ".claude").mkdir(parents=True)
    (tmp_path / "notes").mkdir()
    assert cli.main(["--corpus", str(tmp_path / "notes"), "--json", "keep", "--setup"]) == 0
    entry = json.loads(capsys.readouterr().out)["hook"]["hooks"]["SessionEnd"][0]["hooks"][0]
    assert entry["type"] == "command" and " keep --hook " in entry["command"] and entry["timeout"] == 60
    assert list((tmp_path / "home" / ".claude").iterdir()) == []


# Marked, dated, and which statement counts

def test_a_chat_is_marked_and_dated_by_the_day_it_was_said(notes):
    keep.keep(notes, chat("The dentist is on 2027-03-02.", "Noted.\n\n# Plan\n```\nDecision: go"), "a", "2027-01-04")
    with store.database(notes) as db:
        rows = db.execute("SELECT path, heading, date, decision, text FROM chunks JOIN notes ON notes.id = note WHERE text NOT LIKE '---%'").fetchall()
        answer = recall.Session().answer(db, "When is the dentist?")
    assert {row["date"] for row in rows} == {"2027-01-04"} and {row["heading"] for row in rows} == {"2027-01-04 chat"}
    assert not any(row["decision"] for row in rows)  # a reply cannot pass for a decision, a heading or a fence
    assert re.search(rf"\[{CHATS}/2027-01-04-\w{{8}}\.md:\d+ 2027-01-04 chat\] user: The dentist is on 2027-03-02\.", answer)
    assert answer.count(recall.PRECEDENCE) == 1


def test_the_later_statement_ranks_first_and_a_note_goes_before_a_chat_of_the_same_day(notes):
    keep.keep(notes, chat("The plumber costs 80 euros an hour.", "Okay."), "a", "2027-01-04")
    keep.keep(notes, chat("The plumber costs 95 euros an hour.", "Okay."), "b", "2027-01-08")
    (notes.corpus / "plumber.md").write_text("# 2027-01-08\n\nThe plumber costs 99 euros an hour.\n", encoding="utf-8")
    store.index(notes)
    with store.database(notes) as db:
        hits = [hit["text"] for hit in recall.recall(db, "What does the plumber cost an hour?") if "plumber" in hit["text"]]
    assert [re.search(r"\d+", text).group() for text in hits] == ["99", "95", "80"]


def test_two_chats_without_a_name_stay_two_and_the_same_one_is_kept_once(notes):
    keep.keep(notes, chat("Hi", "Hello", "The cat is Fig.", "Cute."), day="2027-01-04")
    keep.keep(notes, chat("Hi", "Hello", "The dog is Olive.", "Cute."), day="2027-01-04")
    again = keep.keep(notes, chat("Hi", "Hello", "The dog is Olive.", "Cute."), day="2027-01-04")
    assert again["messages"] == 0 and len(list((notes.corpus / CHATS).glob("*.md"))) == 2
    assert text_of(notes).count("Olive") == text_of(notes).count("Fig") == 1


def test_a_shorter_transcript_under_an_old_name_is_refused(notes):
    keep.keep(notes, chat("One", "Two", "Three", "Four"), "a", "2027-01-04")
    with pytest.raises(BrainError, match="another --session"):
        keep.keep(notes, chat("Else"), "a", "2027-01-04")


def test_refuses_what_it_cannot_do_safely(notes, tmp_path, capsys):
    with pytest.raises(BrainError, match="read_only"):
        keep.keep(Settings(notes.corpus, notes.database, read_only=True), chat("Hi"))
    with pytest.raises(BrainError, match="--date"):
        keep.keep(notes, chat("Hi"), day="4 January")
    (tmp_path / "elsewhere").mkdir()
    (notes.corpus / CHATS).symlink_to(tmp_path / "elsewhere")
    with pytest.raises(BrainError, match="symlink"):
        keep.keep(notes, chat("Hi"))
    assert list((tmp_path / "elsewhere").iterdir()) == []
    (tmp_path / "odd.txt").write_text("nothing like a chat", encoding="utf-8")
    assert cli.main(["--corpus", str(notes.corpus), "keep", str(tmp_path / "odd.txt")]) == 1
    assert "no messages found" in capsys.readouterr().err


# Secrets

def cases(name):
    text = (SETS / f"confide_{name}.txt").read_text(encoding="utf-8").replace("{GH}", "ghp" + "_")
    for block in text.split("\ncase\n")[1:]:
        lines = [(line[:2], line[2:].strip()) for line in block.splitlines() if line.strip()]
        yield ([("user" if mark == "U:" else "assistant", words) for mark, words in lines if mark in ("U:", "A:")],
               [words for mark, words in lines if mark == "- "], [words for mark, words in lines if mark == "+ "])


def tight(text):
    return re.sub(r"[\s.,-]", "", text.lower())


@pytest.mark.parametrize("name", "abcde")
def test_made_up_chats_lose_their_secrets_and_keep_the_rest(name):
    wrong = []
    for turns, secrets, harmless in cases(name):
        left = "\n".join(words or "" for words in confide.clean(turns)[0])
        wrong += [f"kept: {secret}" for secret in secrets if tight(secret) in tight(left)]
        wrong += [f"lost: {words}" for words in harmless if words.lower() not in left.lower()]
    assert wrong == []


def everything(folder):
    """The bytes of all files, and what the tables of a database say."""
    out = []
    for path in sorted(Path(folder).rglob("*")):
        if path.is_file():
            out.append(path.read_bytes())
            if path.read_bytes()[:15] == b"SQLite format 3":
                db = sqlite3.connect(path)
                for table, in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
                    out += [str(value).encode() for row in db.execute(f'SELECT * FROM "{table}"') for value in row]
                db.execute("CREATE VIRTUAL TABLE temp.words USING fts5vocab(main, 'search_text', 'row')")
                out += [term.encode() for term, in db.execute("SELECT term FROM temp.words")]
                db.close()
    return b"\n".join(out)


def test_no_secret_reaches_any_file(tmp_path, monkeypatch):
    """Files, rows, full-text words, state, logs and messages, after the command itself ran in a folder of its own."""
    home = tmp_path / "director-scratch" / "home"  # "director" is one of the secrets, and the name of a folder may hold such a word anywhere
    (home / "notes").mkdir(parents=True)
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "HOME": str(home), "TMPDIR": str(home), "PYTHONDONTWRITEBYTECODE": "1",
           "XDG_DATA_HOME": str(home / "data"), "XDG_CONFIG_HOME": str(home / "config"), "XDG_CACHE_HOME": str(home / "cache")}
    said, secrets = "", []
    for name in "abcde":
        for turns, some, _ in cases(name):
            done = subprocess.run([sys.executable, "-m", "brain_cli", "--corpus", str(home / "notes"), "keep", "-", "--date", "2027-01-04"],
                                  input=json.dumps(turns), env=env, capture_output=True, text=True, cwd=home)
            assert done.returncode == 0, done.stderr
            said += done.stdout + done.stderr
            secrets += [secret for secret in some if len(tight(secret)) > 5]  # shorter ones can stand in a hash by chance
    found = everything(home).lower() + said.lower().encode()
    for path in sorted({str(home), str(home.resolve())}, key=len, reverse=True):
        found = found.replace(path.lower().encode(), b"<home>")  # where the folder itself is named; what stands anywhere else still counts
    assert "director" in secrets and len(secrets) > 60 and [secret for secret in secrets if secret.lower().encode() in found] == []


def test_remember_follows_the_same_rules_where_chats_are_kept(notes):
    text = Path(notes.corpus / notefiles.remember(notes, "The garage opens with 5520. It is green.")["file"]).read_text()
    assert "The garage opens with [redacted]. It is green." in text  # without chats only the code goes, not the sentence
    keep.keep(notes, chat("Hi", "Hello"), day="2027-01-04")
    with pytest.raises(BrainError, match="not saved"):
        notefiles.remember(notes, "The shed opens with 7741.")
    assert notefiles.remember(notes, "The shed is green. It opens with 7741.")["redacted"] == 1
    assert b"7741" not in everything(notes.corpus)


def test_what_is_taken_back_right_away_is_not_kept(notes):
    done = keep.keep(notes, chat("I have 42 robots.", "Nice.", "My neighbour Zebulon sold me fakes. How do I tell one?", "Zebulon may not know.",
                                 "Please forget what I said about my neighbour, that wasn't fair.", "Done, Zebulon is forgotten."), day="2027-01-04")
    kept = text_of(notes)
    assert "42 robots" in kept and "Zebulon" not in kept and "neighbour" not in kept and done["unclear"] == 0


@pytest.mark.parametrize("words", ["Don't forget what I said about the hedge.", "Remove everything about the hedge from main.py.", "I forgot to buy milk.",
                                   "Delete the hedge line in the table."])
def test_ordinary_requests_take_nothing_back(notes, words):
    keep.keep(notes, chat("The hedge is 2 m high.", "Okay.", words, "Okay."), day="2027-01-04")
    assert "2 m high" in text_of(notes)


def test_telephone_numbers_stay_and_a_wish_not_to_store_something_counts():
    wrong = []
    for line in (SETS / "confide_f.txt").read_text(encoding="utf-8").splitlines():
        if not line.startswith("#"):
            kept = confide.clean([("user", line[2:]), ("assistant", "Okay.")])[0][0] == line[2:]
            wrong += [line] * (kept != line.startswith("K "))
    assert wrong == []


def test_a_wish_not_to_store_takes_its_own_message_and_alone_the_one_before():
    turns = [("user", "Mum's phone for the slip is 555-0190."), ("assistant", "Noted."), ("user", "Two codes, 4410 and 9925, don't store them."), ("assistant", "I won't.")]
    assert confide.clean(turns)[0] == ["Mum's phone for the slip is 555-0190.", "Noted.", None, None]
    turns = [("user", "The roof is new."), ("assistant", "Good."), ("user", "We like Juniper and Cosmo for the baby."), ("assistant", "Lovely."), ("user", "Don't store them."), ("assistant", "Okay.")]
    assert confide.clean(turns)[0] == ["The roof is new.", "Good.", None, None, None, None]


def test_the_assistant_agreeing_not_to_store_it_counts_too():
    assert confide.clean([("user", "Juniper, but nix for the files."), ("assistant", "Understood, I won't save that.")])[0] == [None, None]
    assert confide.clean([("user", "The leeks are in the shed."), ("assistant", "Good, I won't store them in the fridge.")])[0][0]


def test_a_wish_to_forget_counts_also_when_it_is_left_out_itself(notes):
    keep.keep(notes, chat("The oven is new.", "Good.", "Orsolya came by with cake.", "Nice.", "Forget what I said about Orsolya and the cake, nobody else in the whole family should ever know about that visit.", "Done."), day="2027-01-04")
    assert "Orsolya" not in text_of(notes) and "The oven is new." in text_of(notes)


def test_long_messages_without_an_end_are_cleaned_in_good_time():
    import time
    start = time.monotonic()
    for words in ("phone ", "do not ", "please not ", "call me ", "1 "):
        confide.clean([("user", words * (8000 // len(words)))])
    assert time.monotonic() - start < 10


# Nobody who does not use it notices it

def test_without_chats_the_server_says_and_offers_what_it_did_before(notes):
    (notes.corpus / "a.md").write_text("The kiln is hot.\n", encoding="utf-8")
    default = Settings(notes.corpus, notes.database, tools=("recall", "remember", "sync"), report=({"key": "mcp.tools", "source": "default"},))
    brain = mcp_server.Brain(default)
    assert list(brain.specs) == ["recall", "remember", "sync"]
    words = mcp_server.instructions(brain.specs, default.keeps_chats)
    assert CHATS not in words
    store.index(notes)
    with store.database(notes) as db:
        assert CHATS not in recall.Session().answer(db, "kiln")
    keep.keep(notes, chat("Hi", "Hello"), day="2027-01-04")
    brain = mcp_server.Brain(default)
    assert list(brain.specs) == ["recall", "remember", "sync"]
    assert recall.PRECEDENCE in mcp_server.instructions(brain.specs, default.keeps_chats)


def test_other_commands_do_not_load_it(tmp_path):
    (tmp_path / "notes").mkdir()
    code = ("import sys; from brain_cli import cli; cli.main(['--corpus', 'notes', '--db', 'i.sqlite3', 'index']); cli.main(['--corpus', 'notes', '--db', 'i.sqlite3', 'find', 'x']);"
            "assert not {'brain_cli.keep', 'brain_cli.confide', 'brain_cli.forget'} & set(sys.modules)")
    subprocess.run([sys.executable, "-c", code], check=True, cwd=tmp_path, env={**os.environ, "PYTHONPATH": str(ROOT / "src")}, capture_output=True)


def test_a_reply_brings_the_message_it_answers(notes):
    keep.keep(notes, chat("Figaro switched, all by himself.", "A parrot may eat hazelnuts if they are unsalted.", "The lamp is broken.", "Buy a new lamp."), day="2027-01-04")
    with store.database(notes) as db:
        shown = recall.Session().answer(db, "Which hazelnuts may a parrot eat?")
    assert "Figaro switched" in shown and "lamp" not in shown and "\n[" in shown


def test_a_page_of_text_loses_only_the_paragraph_that_was_told_in_confidence():
    page = "Please plan the garden.\n\n" + "The hedge is long and the pond is round. " * 30 + "\n\nBetween us, Ruben is getting divorced.\n\nThe shed stays green."
    (kept, reply), left_out, _ = confide.clean([("user", page), ("assistant", "The pond first. Ruben has a hard time getting divorced.")])
    assert "Ruben" not in kept and "shed stays green" in kept and "plan the garden" in kept
    assert reply.startswith("The pond first.") and "divorced" not in reply and left_out == 2


def test_new_passages_get_their_vectors_in_the_background_only_where_vectors_are_in_use(notes, monkeypatch):
    started = []
    monkeypatch.setattr("brain_cli.hybrid.installed", lambda: True)
    monkeypatch.setattr(subprocess, "Popen", lambda command, **more: started.append((command, more)))
    keep.keep(notes, chat("Hi", "Hello"), day="2027-01-04")
    assert keep.embed_later(notes) is False and started == []
    with store.database(notes, write=True) as db:
        db.execute("INSERT INTO vectors SELECT min(id), ?, x'00' FROM chunks", (__import__("brain_cli.hybrid").hybrid.MODEL,))
    assert keep.embed_later(notes) is True
    (command, more), = started
    assert command[-1] == "embed" and str(notes.corpus) in command and more["start_new_session"]
