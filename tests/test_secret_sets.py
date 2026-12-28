"""Hundreds of made-up secrets and of harmless look-alikes, one at a time and all together in a notes folder. The sets are in tests/data, in the
order in which they were written; KEEP.md says how each did at first sight. made_up.py invents the values."""

import json
import os
import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import made_up
import pytest

from brain_cli import cli, commands, mcp_server, notefiles, recall, store
from brain_cli.redact import key_shaped, redact_lines, redact_path, redact_text
from brain_cli.settings import Settings

DATA = Path(__file__).with_name("data")
SETS = sorted(path.stem.removeprefix("secrets_") for path in DATA.glob("secrets_*.txt"))


def cases(name):
    return made_up.cases((DATA / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", SETS)
def test_no_made_up_secret_stays_readable(name):
    wrong = []
    for case in cases(f"secrets_{name}.txt"):
        text, values = made_up.fill(case)
        clean, count = redact_text(text)
        if made_up.leaks(clean, text, values):
            wrong.append((case, clean[:200]))
        assert count and clean.count("\n") == text.count("\n"), case
        assert redact_text(clean)[0] == clean, case  # what is printed again stays the same
    assert wrong == []


def test_other_values_in_the_same_places_are_hidden_too():
    """A door code can read like a year or a time, and "harbour79" like a name, so with other values a few stay: at most one in a hundred."""
    texts = [made_up.fill(case, seed) for name in SETS for case in cases(f"secrets_{name}.txt") for seed in (1, 2)]
    wrong = [text for text, values in texts if made_up.leaks(redact_text(text)[0], text, values)]
    assert len(wrong) * 100 <= len(texts), wrong[:20]


@pytest.mark.parametrize("name", SETS)
def test_no_harmless_look_alike_is_touched(name):
    wrong = []
    for case in cases(f"harmless_{name}.txt"):
        for seed in (0, 1, 2):
            text, _ = made_up.fill(case, seed)
            if redact_text(text)[0] != text:
                wrong.append((case, redact_text(text)[0][:200]))
    assert wrong == []


def test_every_set_is_there():
    """Sets named A and a were one file on a Mac, where the disk ignores capitals: 52 files were missing and nobody noticed."""
    letters = "abcdefghijklmnopqrstuvwxyz"
    names = [*"123456789", *letters, *(f"a{letter}" for letter in letters), *(f"b{letter}" for letter in letters), *(f"c{letter}" for letter in letters), "da", "db", "exam"]
    assert set(names) <= set(SETS) == {path.stem.removeprefix("harmless_") for path in DATA.glob("harmless_*.txt")}


def test_no_two_files_differ_only_in_capitals():
    root = DATA.parents[1]
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, text=True) if (root / ".git").exists() else None
    files = [name for name in listed.stdout.split("\0") if name] if listed and not listed.returncode else [str(path) for path in (root / "tests").rglob("*")]
    assert len({name.casefold() for name in files}) == len(files) > 100


def test_there_are_enough_of_both():
    assert sum(len(cases(f"secrets_{name}.txt")) for name in SETS) >= 300 and sum(len(cases(f"harmless_{name}.txt")) for name in SETS) >= 300


TOKENS = [kind for kind in "aws ghp gho ghpat glpat xoxb stripe whsec openai anthropic google gocspx npm pypi hf dop shpat linear notion tskey dckr figma glsa gsk replicate pplx rubygems jwt".split()]


@pytest.mark.parametrize("join", ["\n", "  \n", "\\\n    ", "\n> ", '" +\n  "', "' .\n '"], ids=repr)
@pytest.mark.parametrize("kind", TOKENS)
def test_a_token_that_a_line_end_breaks_is_hidden(kind, join):
    for seed in range(4):
        _, (value,) = made_up.fill(f"«{kind}»", seed)
        for cut in (len(value) // 4, len(value) // 2, len(value) * 3 // 4):
            quote = join[0] if join[0] in "\"'" else ""
            text = f"{'> ' if '>' in join else ''}the kiln {quote}{value[:cut]}{join}{value[cut:]}{quote} after"
            clean = redact_text(text)[0]
            assert clean.startswith(text[:text.index(value[:cut])]) and clean.endswith(" after")
            left = [part for part in (value[:cut], value[cut:]) for at in range(len(part) - 7) if part[at:at + 8] in clean]
            assert not left, (text, clean)


@pytest.fixture
def full(tmp_path):
    """A notes folder with every case as a note, and some of them with a secret in the name."""
    corpus, values = tmp_path / "notes", []
    corpus.mkdir()
    number = 0
    for name in SETS:
        for case in cases(f"secrets_{name}.txt"):
            text, some = made_up.fill(case)
            values += [(text, value) for value in some if not value.isalpha() and " " not in value]  # an ordinary word stands in other notes too
            (corpus / f"{number:04}.md").write_text(f"# Kiln {number}\n\n{text}\n", encoding="utf-8")
            number += 1
    names = [made_up.fill(f"«{kind}»", 9)[1][0] for kind in ("ghp", "aws", "openai", "stripe")] + ["password " + made_up.fill("«simple»", 9)[1][0]]
    for name in names:
        (corpus / f"{name}.md").write_text("marker of a file\n", encoding="utf-8")
    settings = Settings(corpus.resolve(), tmp_path / "index" / "brain.sqlite3")
    settings.database.parent.mkdir()
    return settings, values, names


def bytes_and_words(settings):
    """Everything that the index holds: the bytes of its files, and what its tables and its list of words say."""
    out = [path.read_bytes() for path in settings.database.parent.rglob("*") if path.is_file()]
    with closing(sqlite3.connect(settings.database)) as db:
        for table, in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
            out += [str(value).encode() for row in db.execute(f'SELECT * FROM "{table}"') for value in row]
        db.execute("CREATE VIRTUAL TABLE temp.words USING fts5vocab(main, 'search_text', 'row')")
        out += [term.encode() for term, in db.execute("SELECT term FROM temp.words")]
    return b"\n".join(out).lower()


def longest_word(value):
    """What the full-text index would keep of a secret: its longest run of letters and digits, in small letters."""
    return max(re.findall("[A-Za-z0-9]+", value), key=len).lower()


def test_the_index_file_holds_none_of_them(full):
    settings, values, names = full
    store.index(settings)
    data = bytes_and_words(settings)
    assert b"marker" in data
    left = [(text[:80], value[:12]) for text, value in values if len(longest_word(value)) > 6 and not longest_word(value).isalpha() and longest_word(value).encode() in data and text.lower().count(longest_word(value)) == 1]
    assert left == [] and not [name for name in names if longest_word(name).encode() in data]


def test_no_answer_shows_one(full, capsys, monkeypatch):
    settings, values, names = full
    store.index(settings)
    shown = [json.dumps([commands.find(settings, "kiln password", 1000), commands.why(settings, "marker", 1000), commands.recent(settings, None, 99999, 1000)], ensure_ascii=False)]
    session = recall.Session()
    with store.database(settings) as db:
        shown += [session.answer(db, "password of the kiln"), session.answer(db, every=["marker"]), session.answer(db, every=["kiln"], after="start")]
    for hit in commands.find(settings, "marker", 1000)["hits"]:
        note = notefiles.read_note(settings, hit["cite"])
        assert note["text"].startswith("marker of a file") and note["file"] == hit["file"]
        shown.append(json.dumps(note))
    flags = ["--corpus", str(settings.corpus), "--db", str(settings.database)]
    for value in [names[0], names[4], *(value for _, value in values[:40] if "\n" not in value)]:
        cli.main([*flags, "find", "--", f"password: {value}"])
    text = "\n".join([*shown, *capsys.readouterr()])
    assert "[redacted" in text
    assert not [name for name in names if longest_word(name) in text.lower()]
    assert not [value[:12] for case, value in values if len(value) > 9 and value in text and case.count(value) == 1]


def test_an_edit_takes_a_word_out_of_the_index(tmp_path):
    """A password that no rule can know is in the index until somebody deletes it from the note, and then it is gone from the file as well."""
    settings = Settings(tmp_path, tmp_path.parent / f"{tmp_path.name}.sqlite3")
    for number in range(30):
        (tmp_path / f"{number}.md").write_text(f"Kiln {number}\n")
    note = tmp_path / "a.md"
    for change in ("Nothing of note.\n", "password: velvet4821x\n", None):
        note.write_text("It is velvet4821x here.\n")
        store.index(settings)
        assert b"velvet4821x" in settings.database.read_bytes()
        note.unlink() if change is None else note.write_text(change)
        store.index(settings)
        assert b"velvet4821x" not in settings.database.read_bytes()


def test_a_secret_that_an_edit_brings_in_never_reaches_the_index(tmp_path):
    settings = Settings(tmp_path, tmp_path.parent / f"{tmp_path.name}.sqlite3")
    note = tmp_path / "a.md"
    for number, case in enumerate(cases("secrets_a.txt")[::5]):
        text, values = made_up.fill(case, number)
        note.write_text(f"Kiln {number}.\n")
        store.index(settings)
        note.write_text(f"Kiln {number}.\n\n{text}\n", encoding="utf-8")
        store.index(settings)
        data = settings.database.read_bytes().lower()
        assert not [value for value in values if len(longest_word(value)) > 7 and not value.isalpha() and " " not in value and longest_word(value).encode() in data], case


def test_what_is_typed_at_the_wrong_place_is_not_repeated(tmp_path):
    _, (key,) = made_up.fill("«ghp»")
    _, (word,) = made_up.fill("«simple»")
    env = {**os.environ, "PYTHONPATH": str(Path(cli.__file__).parents[1]), "XDG_DATA_HOME": str(tmp_path), "XDG_CONFIG_HOME": str(tmp_path)}
    for arguments in ([key], ["find", "a", key], ["find", "a", "-n", key], ["--corpus", f"/{key}", "find", "a"], ["--config", f"{key}.toml", "stats"], ["init", f"/proc/{key}"], ["setup", key], ["recent", "--days", key],
                      ["find", "a", f"--password={word}"], ["index", f"password: {word}"], ["keep", f"{key}.json"], ["forget", key]):
        done = subprocess.run([sys.executable, "-m", "brain_cli", "--db", tmp_path / "a.db", *arguments], env=env, cwd=tmp_path, capture_output=True, text=True)
        assert done.returncode and key not in done.stdout + done.stderr and word not in done.stdout + done.stderr, (arguments, done)


def test_an_unexpected_failure_names_no_value(monkeypatch, capsys):
    _, (key,) = made_up.fill("«ghp»")
    monkeypatch.setattr(cli, "run", lambda args: {}[key])
    assert cli.main(["stats"]) == 1
    assert "internal error (KeyError in" in (error := capsys.readouterr().err) and key not in error
    text, _, failed = mcp_server.answer(type("Brain", (), {"call": lambda *_: {}[key]})(), "recall", {}, None)
    assert failed and key not in text


def test_lines_and_counts_belong_together():
    for name in SETS:
        for case in cases(f"secrets_{name}.txt"):
            text, _ = made_up.fill(case, 3)
            lines = text.split("\n")
            clean, counts = redact_lines(lines)
            assert len(clean) == len(counts) == len(lines)
            assert all((count > 0) == (before != after) for before, after, count in zip(lines, clean, counts) if before)
