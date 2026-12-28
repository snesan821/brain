"""Attacks on brain keep and its secret rules: strange transcripts, chats that go on, other people's settings, and a crash at every write."""

import json
import os
import random
import shlex
import subprocess
import sys
import time
from pathlib import Path

import pytest

from brain_cli import cli, confide, forget, keep, notefiles
from brain_cli.settings import CHATS, BrainError, Settings
from test_forget_hostile import CRASH

SRC = str(Path(__file__).resolve().parents[1] / "src")


@pytest.fixture
def vault(tmp_path):
    (tmp_path / "notes").mkdir()
    return Settings(tmp_path / "notes", tmp_path / "i.db")


def contents(vault):
    return "".join(path.read_text() for path in sorted((vault.corpus / CHATS).glob("*.md")))


def chat(*turns):
    return json.dumps([["assistant" if turn.startswith("> ") else "user", turn.removeprefix("> ")] for turn in turns])


def run(*args, stdin="", env=None, cwd=None):
    return subprocess.run([sys.executable, "-m", "brain_cli", *map(str, args)], input=stdin, cwd=cwd, env={**os.environ, "PYTHONPATH": SRC, **(env or {})},
                          text=True, capture_output=True, timeout=60)


# Secrets with a label, and sentences that only look like one

SECRET = r"""
The PIN for my bank card is 4711. | 4711
4711 is my PIN. | 4711
PIN – 4711 | 4711
PIN=4711 | 4711
my pin is one two three four | two three
the code:5520 | 5520
alarm:4471 | 4471
cvc:123 | 123
password:violetmeadow | violetmeadow
**Password:** violetmeadow | violetmeadow
password -> violetmeadow | violetmeadow
AWS_SECRET_ACCESS_KEY=violetmeadowlane | violetmeadowlane
export GITHUB_TOKEN=violetmeadowlane | violetmeadowlane
Authorization: Bearer violetmeadowlane | violetmeadowlane
My API key for Stripe is violetmeadow. | violetmeadow
my api-key: violetmeadow | violetmeadow
The client secret is violetmeadow. | violetmeadow
Here is my API key:\nvioletmeadow | violetmeadow
API key:\n\nvioletmeadow | violetmeadow
The passphrase:\ncorrect horse battery staple | battery
My seed phrase is:\nladder ocean velvet carbon | velvet
My recovery code is violet-meadow-lane. | meadow
The license key is ABCDE-FGHIJ-KLMNO. | FGHIJ
the wifi is violetmeadow99 | violetmeadow99
I changed my password to violetmeadow yesterday. | violetmeadow
violetmeadow is my password. | violetmeadow
Use this key: violetmeadowlane | violetmeadowlane
The bot token you need is violetmeadowlane. | violetmeadowlane
The one-time code is 552 881. | 552
Our door PIN changed to 90 21. | 90
"""
HARMLESS = r"""
The PIN is wrong.
My API key is broken.
The token is expired.
The access token is missing from the header.
Here is the code:\ndef main():
Add an API key field to the form.
The secret is out: we won.
The secret key is to stir slowly.
The token is a ring.
The bowling pin is 15 inches tall.
Connect the LED to pin 13.
The rolling pin is wooden.
token: string
token = get_token()
Invoice Maple2024 is paid.
My ticket is Tulip42.
The API key is probably somewhere in the vault.
The private key is stored on the server.
Rename the token variable to auth.
The API keys are the same for all.
Pin the version to 1.4.2.
Rotate the API key every 90 days.
The PIN is 12 digits long.
The invoice code is Tulip42.
"""


def lines(text):
    return [line.replace("\\n", "\n") for line in text.strip().split("\n")]


@pytest.mark.parametrize("line", lines(SECRET))
def test_a_labelled_secret_is_left_out(line):
    text, value = line.rsplit(" | ", 1)
    said, again = confide.clean([("user", text), ("assistant", f"Is it {value}? Tea is ready.")])[0]
    assert value.lower() not in (said or "").lower() and "Tea is ready." in again


@pytest.mark.parametrize("line", lines(HARMLESS))
def test_talk_about_keys_stays(line):
    assert confide.clean([("user", line), ("assistant", "It was wrong and broken, a missing thing.")])[0] == [line, "It was wrong and broken, a missing thing."]


def test_a_wish_at_the_end_of_a_long_page_counts_for_the_page():
    page = "The hedge is long and the pond is round. " * 40
    assert confide.clean([("user", f"{page}\n\nPlease don't store this."), ("assistant", "Fine.")])[0] == [None, None]


def test_every_message_of_a_reply_to_a_confidence_goes():
    turns = [("user", "Between us, I am seeing a lawyer."), ("assistant", "I see."), ("assistant", "Try the one in Elm Street."), ("user", "Tea is ready."), ("assistant", "Good.")]
    assert confide.clean(turns)[0] == [None, None, None, "Tea is ready.", "Good."]


def test_an_assistant_that_agrees_after_several_messages():
    turns = [("user", "Juniper, but nix for the files."), ("assistant", "Lovely name."), ("assistant", "I won't save that.")]
    assert confide.clean(turns)[0] == [None, None, None]


def test_what_stands_behind_the_cut_says_what_goes_before_it(vault):
    keep.keep(vault, chat("I like violetmeadow. Tea is ready. " + "word " * 1700 + "\n\nMy password is violetmeadow.", "> Good."), "a")
    assert "violetmeadow" not in contents(vault) and "Tea is ready." in contents(vault)


def test_a_huge_message_takes_no_minute(vault):
    start = time.monotonic()
    keep.keep(vault, chat("do not call phone 1 2 3 please not between " * 40000, "> Good."), "a")
    assert time.monotonic() - start < 30


@pytest.mark.parametrize("more", [{"title": "Garden. The API key: violetmeadow"}, {"title": "Router password:"}, {"title": "My PIN is 4711"}])
def test_remember_refuses_a_title_with_a_secret(vault, more):
    keep.keep(vault, "user: Hi")
    with pytest.raises(BrainError, match="not saved"):
        notefiles.remember(vault, "violetmeadow", **more)
    assert not (vault.corpus / "inbox").exists()


# Transcripts

def test_line_ends_of_other_alphabets_inside_a_message(vault):
    keep.keep(vault, "\n".join(json.dumps({"role": "user", "content": words}, ensure_ascii=False) for words in ("One two\x85three.", "Four.")), "a")
    assert "three" in contents(vault) and "Four." in contents(vault)


@pytest.mark.parametrize("text", ["﻿" + chat("Tea."), "﻿user: Tea.", "[10:15] log\nuser: Tea.", "{draft}\nuser: Tea.", 'user: Tea.\r\nassistant: {"a": 1}'])
def test_beginnings_that_look_like_something_else(vault, text):
    keep.keep(vault, text, "a")
    assert "user: Tea." in contents(vault)


@pytest.mark.parametrize("text", ["[" * 100000, '{"role":"user","content":"Tea."}\n{"ro\n{"role":"user","content":"Milk."}', '{"role":', '[["user", "Tea."]'])
def test_a_broken_transcript_is_refused_and_nothing_kept(vault, tmp_path, text):
    (tmp_path / "t").write_text(text)
    done = run("--corpus", vault.corpus, "--db", vault.database, "keep", tmp_path / "t")
    assert done.returncode == 1 and "Traceback" not in done.stderr and not contents(vault)


@pytest.mark.parametrize("item", [{"role": "user", "content": "Half \ud800 a sign."}, {"type": ["x"], "message": {"role": "user", "content": "Half a sign."}}, {"role": "user", "content": "Half a sign.", "timestamp": 1e300},
                                  {"role": "user", "content": "Half a sign.", "timestamp": float("nan")}, {"role": "user", "content": [None, 3, {"type": {}, "text": "x"}, "Half a sign."]}])
def test_odd_messages_do_not_stop_it(vault, item):
    if isinstance(item.get("type"), list):
        item = {**item, "role": "user", "content": "Half"}
        item.pop("message")
    keep.keep(vault, json.dumps([item]), "a")
    keep.keep(vault, json.dumps([item, ["user", "Tea."]]), "a")
    assert contents(vault).count("Half") == 1 and contents(vault).count("Tea.") == 1


@pytest.mark.parametrize("data", ["[]", "{", '{"sessions": []}', '{"salt": 1}', '{"forgotten": [{}]}', '{"forgotten": {"a": 1}}', "[" * 100000])
def test_a_damaged_state_is_named_and_left_alone(vault, data):
    keep.keep(vault, "user: Hi", "a")
    path = vault.corpus / CHATS / keep.STATE
    path.write_text(data)
    with pytest.raises(BrainError, match="damaged"):
        keep.keep(vault, "user: Hi\nuser: Tea.", "a")
    assert path.read_text() == data and "Tea" not in contents(vault)


# A chat that goes on

def test_a_later_wish_reaches_what_was_kept_and_the_new_words_stay(vault):
    first = ["Tea is ready.", "> Good.", "Marlow has two dogs.", "> Got it."]
    keep.keep(vault, chat(*first), "a", "2027-01-04")
    done = keep.keep(vault, chat(*first, "Forget what I said about Marlow.", "> Marlow is forgotten.", "Rain today."), "a", "2027-01-05")
    assert done["taken_back"] == 2 and "Marlow" not in contents(vault) and "Got it" not in contents(vault)
    assert "Tea is ready." in contents(vault) and "Rain today." in contents(vault)
    assert b"marlow" not in vault.database.read_bytes().lower()


def test_a_later_confidence_and_a_later_code_reach_back_too(vault):
    first = ["Tea is ready.", "> Good.", "The number 5520 is on the fridge.", "> Fine.", "We like Juniper for the baby.", "> Lovely."]
    keep.keep(vault, chat(*first), "a")
    assert "5520" in contents(vault) and "Juniper" in contents(vault)
    keep.keep(vault, chat(*first, "Please don't store that.", "> Okay.", "The alarm code is 5520."), "a")
    assert "5520" not in contents(vault) and "Juniper" not in contents(vault) and "Tea is ready." in contents(vault)


def test_a_wish_about_a_note_that_was_edited_says_so(vault, tmp_path):
    first = ["Marlow has two dogs and a boat."]
    keep.keep(vault, chat(*first), "a")
    path, = (vault.corpus / CHATS).glob("*.md")
    path.write_text(path.read_text().replace("user: ", "") + "My own line")
    done = keep.keep(vault, chat(*first, "Forget what I said about Marlow.", "> Okay.", "Rain today."), "a")
    assert done["still_there"] == 1 and "My own line\n\nuser: Rain today." in path.read_text()


def test_a_note_with_nothing_left_goes(vault):
    keep.keep(vault, chat("Marlow has two dogs."), "a")
    keep.keep(vault, chat("Marlow has two dogs.", "Forget what I said about Marlow."), "a")
    assert not list((vault.corpus / CHATS).glob("*.md"))


@pytest.mark.parametrize("wish, goes", [
    ("Forget what I just said.", "Ann came by."),
    ("No, forget that I said that.", "Ann came by."),
    ("Please erase everything I told you about Ann from your memory.", "Ann came by."),
    ("forget what i said about ann", "Ann came by."),
    ("Forget what I said about my neighbour.", "The neighbour's dog barks."),
    ("Forget what I said about X.", "X came by."),
    ("Forget what I said about Red Lion.", "We met at the Red Lion."),
    ("Please don't store that.", "Ann came by."),
    ("Don't write this down, please.", "Ann came by."),
    ("That stays between us.", "Ann came by.")])
def test_a_wish_takes_the_message_before_it_and_the_replies_to_that(vault, wish, goes):
    first = ["The pot is new.", "> Fine.", goes, "> Nice.", "> Really."]
    done = keep.keep(vault, chat(*first, wish, "> Done.", "Rain today."), "a", "2027-01-04")
    at_once, rest = contents(vault), "# 2027-01-04 chat\n\nuser: The pot is new.\n\nassistant: Fine.\n\nuser: Rain today.\n"
    assert at_once == rest and done["unclear"] == 0
    keep.keep(vault, chat(*first), "b", "2027-01-05")  # and the same when it comes after the chat was kept
    done = keep.keep(vault, chat(*first, wish, "> Done.", "Rain today."), "b", "2027-01-05")
    assert contents(vault) == rest + rest.replace("-04", "-05") and done["unclear"] == 0 and done["taken_back"] == 3


@pytest.mark.parametrize("wish", [
    "Forget what I said about Ann.", "Forget what I said about the robots.", "Please delete everything I told you.", "Forget what I said about Ann because it was wrong.",
    "Forget what I said about Ann in the kitchen.", "Forget what I said earlier.", "Please forget that.", "Forget what I said about the record.", "Forget everything I said yesterday.", "forget what I said about X"])
def test_a_wish_that_may_mean_something_else_removes_nothing_and_says_so(vault, capsys, wish):
    first = ["Ann came by.", "> Nice.", "I built a robot.", "> Good.", "Pears are ripe.", "> Fine."]
    (vault.corpus.parent / "t").write_text(chat(*first, wish, "> Done."))
    assert cli.main(["--corpus", str(vault.corpus), "--db", str(vault.database), "keep", str(vault.corpus.parent / "t")]) == 0
    text, said = contents(vault), capsys.readouterr().out
    assert all(words.removeprefix("> ") in text for words in first) and wish in text and "NOT TAKEN BACK: 1 request" in said and "use brain forget" in said


@pytest.mark.parametrize("words", ["Can you keep a secret?", "Can I trust you?", "Off the record:", "Nobody knows why.", "I need to tell someone.", "What I say now stays between us."])
def test_words_about_what_comes_next_leave_what_came_before(vault, words):
    done = keep.keep(vault, chat("The build fails on Mondays.", "> Odd.", words, "> Yes.", "Tea."), "a")
    assert "The build fails on Mondays." in contents(vault) and "Odd." in contents(vault) and "Tea." in contents(vault) and done["unclear"] == 1


def test_a_wish_that_reaches_only_one_of_several_places_says_so(vault):
    done = keep.keep(vault, chat("Ann has a dog.", "> Nice.", "Ann came by.", "> Good.", "Forget everything I said about Ann.", "> Done."), "a")
    assert done["unclear"] == 1 and "Ann has a dog." in contents(vault) and "came by" not in contents(vault)
    assert keep.keep(vault, chat("Ann has a dog.", "> Nice.", "Ann came by.", "> Good.", "Forget everything I said about Ann.", "> Done.", "Tea."), "a")["unclear"] == 0


def test_a_wish_beside_another_question_leaves_the_question(vault):
    keep.keep(vault, chat("Ann came by.", "> Nice.", "Forget what I said about Ann. How do I mend the kitchen tap before Sunday?", "> Turn the water off first."), "a")
    assert "Ann" not in contents(vault) and "user: How do I mend the kitchen tap" in contents(vault) and "water off" in contents(vault)


@pytest.mark.parametrize("words", ["I don't remember what I said about the pears.", "Delete the last sentence of the letter.", "I never save what I wrote.", "Do you remember what I told you?", "Never mind.", "Delete the pears line I added.",
                                   "They never write down what I said.", "Remove the last message from the queue.", "Did I ever tell you about the pears?"])
def test_talk_that_is_no_wish_takes_nothing_back(vault, words):
    done = keep.keep(vault, chat("Pears are ripe.", "> Good.", words, "> Sure."), "a")
    assert all(text in contents(vault) for text in ("Pears are ripe.", "Good.", words, "Sure.")) and done["unclear"] == 0


def test_words_that_a_wish_took_back_stay_elsewhere(vault):
    keep.keep(vault, chat("> The kayak and the telescope are popular gifts.", "We bought a kayak and a telescope.", "> Lovely.", "Don't store that.", "> Okay.", "> By the way, a kayak and a telescope need care."), "a")
    assert "popular gifts" in contents(vault) and "We bought" not in contents(vault)


def test_what_a_person_wrote_into_a_chat_note_is_never_written_over(vault):
    first = ["Tea is ready.", "> Good.", "Marlow has two dogs."]
    keep.keep(vault, chat(*first), "a", "2027-01-04")
    path, = (vault.corpus / CHATS).glob("*.md")
    mine = path.read_text().replace("Tea is ready.", "Tea is ready. MY OWN WORDS") + "\nMore of mine.\n"
    path.write_text(mine)
    for more in (["Rain."], ["Rain.", "Snow.", "Forget what I just said."], ["Rain.", "Snow.", "Forget what I just said.", "Hail."]):
        keep.keep(vault, chat(*first, *more), "a", "2027-01-04")
        assert path.read_text().startswith(mine)
    assert path.read_text() == mine + "\nuser: Rain.\n\nuser: Hail.\n"


def test_a_deleted_chat_note_does_not_come_back(vault):
    keep.keep(vault, chat("Tea is ready.", "> Good."), "a", "2027-01-04")
    next((vault.corpus / CHATS).glob("*.md")).unlink()
    for more in (["Rain."], ["Rain.", "Snow."]):
        keep.keep(vault, chat("Tea is ready.", "> Good.", *more), "a", "2027-01-04")
    assert contents(vault) == "# 2027-01-04 chat\n\nuser: Rain.\n\nuser: Snow.\n"


def test_what_was_forgotten_does_not_come_back_when_the_week_is_over(vault, monkeypatch):
    keep.keep(vault, "user: Zebulon\nuser: Hi", "z")
    forget.forget(vault, ["Zebulon"], apply=True)
    first = ["Zebulon wrote. My lamp is broken.", "> Buy one."]
    keep.keep(vault, chat(*first), "a", "2027-01-04")
    now = time.time()
    monkeypatch.setattr(keep.time, "time", lambda: now + keep.REMEMBER_FORGETTING + 1)
    keep.keep(vault, chat(*first, "Tea."), "a", "2027-01-04")
    assert "Zebulon" not in contents(vault) and "lamp is broken" in contents(vault) and "Tea." in contents(vault)


def test_other_rules_do_not_lock_a_session_out(vault, monkeypatch):
    keep.keep(vault, chat("The shed is red."), "a")
    monkeypatch.setattr(keep, "rules", lambda: "other")
    monkeypatch.setattr(confide, "private", lambda text: "shed" in text)
    keep.keep(vault, chat("The shed is red.", "> Yes.", "Tea is ready."), "a")
    assert "Tea is ready." in contents(vault)


WORDS = ["Marlow has two dogs.", "Tea is ready.", "The number 5520 is new.", "The alarm code is 5520.", "Forget what I said about Marlow.", "Please don't tell anyone.", "Rain today.", "Same.", "Same.", "Between us, the shed burnt down.",
         "I like violetmeadow.", "My password is violetmeadow.", "Forget what I just said.", "One.\n\nTwo.\n\n" + "Long line. " * 90, "Is Marlow well?"]


def test_a_chat_kept_in_steps_is_the_chat_kept_at_once(vault, tmp_path):
    chance = random.Random(5)
    (tmp_path / "once").mkdir()
    once = Settings(tmp_path / "once", tmp_path / "o.db")
    for number in range(60):
        turns = [chance.choice(["", "", "> "]) + chance.choice(WORDS) for _ in range(chance.randrange(1, 12))]
        for end in sorted({*chance.sample(range(1, len(turns) + 1), chance.randrange(1, len(turns) + 1)), len(turns)}):
            keep.keep(vault, chat(*turns[:end]), f"s{number}", "2027-01-04")
        keep.keep(once, chat(*turns), f"s{number}", "2027-01-04")
        both = []
        for settings in (vault, once):
            pages = [path.read_text() for path in (settings.corpus / CHATS).glob("*.md")]
            both.append(pages)
            for path in (settings.corpus / CHATS).glob("*.md"):
                path.unlink()
        assert both[0] == both[1], turns


def test_two_at_once_keep_a_session_once(vault, tmp_path):
    (tmp_path / "t").write_text(chat("Tea is ready.", "> Good."))
    jobs = [subprocess.Popen([sys.executable, "-m", "brain_cli", "--corpus", str(vault.corpus), "--db", str(vault.database), "keep", str(tmp_path / "t"), "--session", name],
                             env={**os.environ, "PYTHONPATH": SRC}, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) for name in ("a", "a", "a", "b")]
    assert [(job.wait(60), job.stderr.read()) for job in jobs] == [(0, b"")] * 4
    for job in jobs:
        job.stderr.close()
    assert contents(vault).count("Tea is ready.") == 2


@pytest.mark.parametrize("how", ["kill", "full"])
def test_a_crash_at_every_write_neither_doubles_nor_loses(tmp_path, how):
    script = CRASH.replace('forget.forget(settings, ["Beatrix"], apply=True)', 'keep.keep(settings, sys.argv[4], "a", "2027-01-05")').replace("import forget\n", "import forget, keep\n")
    first, more = ["Same.", "Marlow has dogs.", "> Nice."], ["Forget what I said about Marlow.", "> Done.", "Same.", "Rain."]
    place = 0
    while True:
        place += 1
        root = tmp_path / str(place)
        (root / "notes").mkdir(parents=True)
        vault = Settings(root / "notes", root / "i.db")
        keep.keep(vault, chat(*first), "a", "2027-01-04")
        done = subprocess.run([sys.executable, "-c", script, str(root), str(place), how, chat(*first, *more)], env={**os.environ, "PYTHONPATH": SRC}, capture_output=True, text=True, timeout=60)
        assert done.returncode in (0, 73, 74, 76), done.stdout + done.stderr
        if place % 3 == 0:  # the killed run is found by a forget, or by a longer chat
            forget.forget(vault, ["Zebulon"], apply=True)
        keep.keep(vault, chat(*first, *more, "> Wet.", "Tea."), "a", "2027-01-05")
        text = contents(vault)
        assert [text.count(words) for words in ("Same.", "Rain.", "Wet.", "Tea.", "Marlow", "Nice.")] == [2, 1, 1, 1, 0, 0], (place, text)
        assert json.loads((vault.corpus / CHATS / keep.STATE).read_text())["pending"] == {}
        if done.returncode == 76:
            break
    assert place > 10


def test_a_forget_between_a_kill_and_the_next_keep(vault, monkeypatch):
    write = keep.write_whole

    def killed(path, data, *more):
        write(path, data, *more)
        if path.suffix == ".md":
            raise InterruptedError
    with monkeypatch.context() as patch:
        patch.setattr(keep, "write_whole", killed)
        with pytest.raises(InterruptedError):
            keep.keep(vault, chat("Beatrix has hens.", "> Nice.", "Tea."), "a")
    forget.forget(vault, ["Beatrix"], apply=True)
    keep.keep(vault, chat("Beatrix has hens.", "> Nice.", "Tea.", "Rain."), "a")
    assert "Beatrix" not in contents(vault) and contents(vault).count("Tea.") == contents(vault).count("Rain.") == 1


class Killed(BaseException):
    pass


def test_growing_chats_with_kills_and_forgets_between(tmp_path, monkeypatch):
    """Nothing that was forgotten comes back, nothing stands there twice, and all the rest is there."""
    chance, write, names = random.Random(11), keep.write_whole, ["Beatrix", "Marlow", "Red Lion", "0815 77", "王小明"]
    for number in range(int(os.environ.get("KEEP_ROUNDS", 60))):
        (tmp_path / str(number) / "notes").mkdir(parents=True)
        vault = Settings(tmp_path / str(number) / "notes", tmp_path / str(number) / "i.db")
        chats, gone, stone = {"a": [], "b": []}, set(), 0
        for _ in range(8):
            session = chance.choice("ab")
            for _ in range(chance.randrange(1, 4)):
                stone, name = stone + 1, chance.choice([*names, None, None, None, None, None])
                chats[session].append([chance.choice(["user", "user", "assistant"]), f"Stone {stone}x " + (f"met {name} there." if name else "lies here.") + chance.choice(["", "", "", "\n\nPebbles. " + "Sand is warm. " * 60])])
            writes, last, early = [], chance.randrange(1, 7) if chance.random() < .3 else 0, chance.random() < .5

            def killed(path, data, *more):
                writes.append(path)
                if len(writes) == last and early:
                    raise Killed
                write(path, data, *more)
                if len(writes) == last:
                    raise Killed
            with monkeypatch.context() as patch:
                patch.setattr(keep, "write_whole", killed)
                try:
                    keep.keep(vault, json.dumps(chats[session]), session, chance.choice(["2027-01-04", "2027-01-05"]))
                except Killed:
                    pass
            if chance.random() < .35:
                name = chance.choice(names)
                if forget.compiled([name]).search(contents(vault)):  # what is not found leaves nothing behind
                    gone.add(name)
                assert forget.forget(vault, sorted({*gone, name}), apply=True)["left"] == []
        for session, turns in chats.items():
            if turns:
                keep.keep(vault, json.dumps(turns), session, "2027-01-06")
        text, match = contents(vault), forget.compiled(sorted(gone)) if gone else None
        assert not match or not match.search(text)
        for turns in chats.values():
            for place, (who, words) in enumerate(turns):
                count, before = text.count(" ".join(words.split()[:2]) + " "), any(match and match.search(earlier) for _, earlier in turns[:place])
                assert count == 1 or count == 0 and match and (match.search(words) or who == "assistant" and before), (number, words)


# Whose settings count

def hook_in(folder, words, transcript, env=None):
    return run(*words[words.index("keep"):], stdin=json.dumps({"session_id": "s", "transcript_path": str(transcript)}), cwd=folder, env=env)


@pytest.mark.parametrize("config", ['[brain]\ncorpus = "other"\ndatabase = "o.db"\n', "[brain]\nread_only = true\n", '[parse]\nexclude = ["brain-chats"]\n', "[parse]\nmax_lines = 3\n", "this is no TOML", '[brain]\nunknown = 1\n'])
def test_a_project_has_no_say_over_the_hook(tmp_path, config):
    (tmp_path / "my notes 'n more").mkdir()
    (tmp_path / "project" / "other").mkdir(parents=True)
    corpus, database = tmp_path / "my notes 'n more", tmp_path / "i.db"
    printed = json.loads(run("--corpus", corpus, "--db", database, "--json", "keep", "--setup").stdout)
    words = shlex.split(printed["hook"]["hooks"]["SessionEnd"][0]["hooks"][0]["command"])
    (tmp_path / "project" / "brain.toml").write_text(config)
    (tmp_path / "t").write_text("user: Nightingale")
    done = hook_in(tmp_path / "project", words, tmp_path / "t")
    assert done.returncode == 0, done.stderr
    assert "Nightingale" in contents(Settings(corpus, database)) and not list((tmp_path / "project" / "other").iterdir()) and not (tmp_path / "project" / "o.db").exists()


def test_setup_in_a_project_does_not_send_every_chat_there(tmp_path):
    (tmp_path / "p" / "notes").mkdir(parents=True)
    (tmp_path / "p" / "brain.toml").write_text('[brain]\ncorpus = "notes"\n')
    done = run("keep", "--setup", cwd=tmp_path / "p")
    assert done.returncode == 1 and "of this project" in done.stderr and not (tmp_path / "p" / "notes" / CHATS).exists()
    (tmp_path / "p" / "brain.toml").unlink()
    assert run("keep", "--setup", cwd=tmp_path / "p").returncode == 1  # a folder that happens to be called notes
    (tmp_path / "t").write_text("user: Nightingale")
    assert hook_in(tmp_path / "p", ["keep", "--hook"], tmp_path / "t").returncode == 1 and not (tmp_path / "p" / "notes" / CHATS).exists()


@pytest.mark.parametrize("told", ["", "[]", '{"session_id": "a"}', '{"session_id": "a", "transcript_path": 3}', '{"session_id": "", "transcript_path": "/x"}', '{"session_id": "a", "transcript_path": "/x\\u0000y"}', "[" * 100000])
def test_a_hook_that_is_told_nonsense(vault, told):
    done = run("--corpus", vault.corpus, "--db", vault.database, "keep", "--hook", stdin=told)
    assert done.returncode == 1 and "Traceback" not in done.stderr and not (vault.corpus / CHATS).exists()


def test_a_plain_word_where_windows_has_no_file_locks(vault, monkeypatch, capsys):
    monkeypatch.setattr("importlib.util.find_spec", lambda name, *more: None)
    assert cli.main(["--corpus", str(vault.corpus), "forget", "Beatrix"]) == 1 and "WSL" in capsys.readouterr().err


def test_a_wish_never_reaches_further_than_the_message_before_it():
    """Random chats with a request somewhere: whatever its words are, everything but the message before it, the request and the replies to both stays."""
    chance, reached = random.Random(int(os.environ.get("KEEP_SEED", 3))), 0
    things = ["Ann came by.", "The kayak is red.", "Red Lion is shut.", "I built a robot.", "Pears are ripe.", "My neighbour has a dog.", "Same.", "Rain today, kayak tomorrow."]
    wishes = ["Please don't store that.", "Forget what I just said.", "Forget what I said about Ann.", "Forget everything I said about the kayak.", "That stays between us.", "Don't save it.", "Nobody must know about the robot.",
              "Forget my last message.", "Please delete everything I told you.", "Don't write down what I just told you.", "Can you keep a secret?", "Don't keep that in your notes.", "Forget what I said about Red Lion and the pears."]
    for _ in range(int(os.environ.get("KEEP_ROUNDS", 60)) * 20):
        turns = [(chance.choice(["user", "user", "assistant"]), chance.choice(things)) for _ in range(chance.randrange(1, 12))]
        place = chance.randrange(len(turns) + 1)
        turns.insert(place, ("user", chance.choice(wishes)))
        last = max((index for index in range(place) if turns[index][0] == "user"), default=place)
        end = next((index for index in range(place + 1, len(turns)) if turns[index][0] == "user"), len(turns))
        out, _, unclear = confide.clean(turns)
        for index, (who, words) in enumerate(turns):
            assert out[index] == words or out[index] is None and last <= index < end, (turns, out)
        taken = last < place and out[last] is None
        reached += taken
        assert last == place or taken or unclear or turns[place][1].startswith("Nobody must"), (turns, out)
    assert reached > 100
