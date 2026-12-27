"""A list shows the rows and how many there are, and never a number of its own: every earlier way to add them up was wrong somewhere.

total_lists.jsonl holds 581 lists that Claude Sonnet 5.6 wrote on December 23, 2026: 481 (kind trap) in which a plain sum is wrong,
and 100 plain ones. right is the model's own answer, kept for reading; no test uses it.
"""

import json
import random
import re
import sys
import types
from pathlib import Path

import pytest

from brain_cli import recall, store
from brain_cli.settings import Settings, resolve_settings

DEEP = 4 if sys.platform == "darwin" else 6  # macOS stops at 1,024 bytes a path
THREE = ["2026-04-01 coffee $3", "2026-04-02 coffee $4", "2026-04-03 coffee $6"]
# What a sum got wrong once, each written behind the three rows. All have the word and an amount, so all have to be listed.
FOURTH = ["2026-04-04 coffee CHF 5", "2026-04-04 coffee C$5", "2026-04-04 coffee $5 CAD", "2026-04-04 coffee 5 USD", "2026-04-04 coffee $5 payment failed",
          "2026-04-04 coffee $5 (pending)", "2026-04-04 almost bought coffee for $5", "2026-04-04 ~~coffee $5~~", "- [ ] coffee $5", "2026-04-04 coffee -$5", "2026-04-04 coffee −$5",
          "2026-04-04 coffee ($5)", "2026-04-04 coffee refund: $5", "- $5 coffee", "2026-04-04 coffee $5 split with Ann", "2026-04-04 coffee $5 x2", "2026-04-04 coffee $5-7",
          "2026-04-30 coffee total $13", "2026-04-30 Monthly coffee $13", "2026-04-04 coffee $1,25", "2026-04-04 coffee $.50", "2026-04-04 coffee $123456789012345678901234567890.75",
          "2026-04-04 coffee $9999999999999999999999999999.99", "2026-04-03 I spent $6 on coffee", "assistant: coffee $5", "Ann: coffee $5", "| coffee | $5 |", "```\ncoffee $5\n```",
          "2026-04-04 coffee $5\ncard declined", "# coffee $6", "# I spent $6 on coffee", "## coffee refund -$5", "# Coffee $5 was refunded", "# coffee $6\ncoffee $3"]
HEAD = re.compile(r"\((\d+) matches(; all shown)?((?:; (?:nothing for [^;]*|no (?:amount of money|sign) with [^;]*|\d+ more have the words but no amount or sign"
                  r"|\d+ assistant replies with the same text as the message before them left out))*)\.\)")


def ask(folder, items, files, **options):
    for name, passages in files.items():
        path = Path(folder, "notes", name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n\n".join(passages) + "\n", encoding="utf-8")
    settings = Settings(Path(folder, "notes"), Path(folder, "index.sqlite3"))
    store.index(settings)
    with store.database(settings) as db:
        return recall.Session().answer(db, every=items, **options)


def rows_of(answer, files):
    """The rows of an answer. Fails when a line is anything but the count, a day or the words of a note behind their cite."""
    head, *lines = answer.splitlines()
    assert HEAD.fullmatch(head), head
    rows = [line for line in lines if not re.fullmatch(r"(?:\d{4}-\d\d-\d\d|undated):", line)]
    assert len(rows) == int(HEAD.fullmatch(head)[1])
    for row in rows:
        file = next(file for file in files if row.startswith(file + ":"))
        said = row[len(file) + 1:].partition(" ")[2]
        assert said and said in " ".join("\n\n".join(files[file]).split()), row
    return rows


@pytest.mark.parametrize("passage", FOURTH)
def test_every_row_is_shown_as_it_is_written_and_nothing_is_added_up(tmp_path, passage):
    for number, passages in enumerate(([*THREE, passage], [passage, *THREE])):
        rows = rows_of(ask(tmp_path / str(number), ["coffee $"], {"journal.md": passages}), {"journal.md": passages})
        assert len(rows) == 4 and any(row.endswith(" " + " ".join(passage.split())) for row in rows)


def test_the_lists_that_a_model_wrote_get_no_sum(tmp_path):
    for number, line in enumerate((Path(__file__).parent / "total_lists.jsonl").open(encoding="utf-8")):
        row = json.loads(line)
        files = {row["file"]: row["passages"]}
        rows_of(ask(tmp_path / str(number), row["search"], files), files)


def test_a_mention_without_an_amount_is_counted(tmp_path):
    files = {"journal.md": [*THREE, "# The last coffee was refunded"]}
    assert ask(tmp_path, ["coffee $"], files).startswith("(3 matches; all shown; 1 more have the words but no amount or sign.)")
    assert ask(tmp_path, ["coffee $", "coffee"], files).startswith("(4 matches; all shown.)")


def test_no_list_is_longer_than_its_limit(tmp_path):
    from jsonschema import Draft202012Validator

    from brain_cli import mcp_server

    rng = random.Random(1223)
    for number in range(12):
        folder = tmp_path / str(number) / rng.choice(["notes", "/".join(["z" * 180] * DEEP)])
        folder.mkdir(parents=True)
        (count, fill), step = rng.choice([(1500, 0), (300, 90), (40, 3000)]), rng.choice([0, 1, 30])
        days = [f"{1900 + day // 372:04}-{1 + day // 31 % 12:02}-{1 + day % 28:02}" for day in range(0, count * step, step)] if step else ["2026-04-05"] * count
        (folder / "2026-04-05.md").write_text("\n\n".join(f"{day} coffee ${rng.randint(1, 99)} {'x' * fill}" for day in days), encoding="utf-8")
        brain = mcp_server.Brain(resolve_settings(types.SimpleNamespace(corpus=str(tmp_path / str(number)), database=str(tmp_path / f"{number}.db"), config=None)))
        brain.index_on_start()
        items = ["coffee $", *("q" * 99 + f"{chr(97 + n)}" for n in range(11))]
        asked = dict(every=items, request="coffee " * 9, topics=["z"])
        first = brain.call("recall", asked, Draft202012Validator)
        assert len(first) <= recall.LISTED and ("2026-04-05.md:" in first or "with after start" in first)
        after, seen = "start", 0
        while after:
            answer = brain.call("recall", dict(asked, after=after), Draft202012Validator)
            found = answer.count("2026-04-05.md:")
            assert len(answer) <= recall.LISTED and found
            seen, after = seen + found, (re.search(r"ask again with after ([0-9a-f]{12})", answer) or [None, None])[1]
        assert seen == count
