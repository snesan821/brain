"""The results page of the test in bench/first says what its receipts hold."""

import collections
import hashlib
import json
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "bench" / "first"
PAGE = (FOLDER / "RESULTS-FIRST.md").read_text(encoding="utf-8")
FAULTY = {"e-04/F_SH_Top04_035", "e-04/F_SH_Top04_037"}


@pytest.fixture(scope="module")
def receipts():
    return [json.loads(line) for line in (FOLDER / "receipts.jsonl").open(encoding="utf-8")]


def score(receipts, arm, verdict, skip=()):
    seconds, runs = collections.defaultdict(list), [r for r in receipts if r["stage"] == "final" and r["arm"] == arm and r["task"] not in skip]
    for r in receipts:
        if r["stage"] == "quiet" and r["arm"] == arm:
            seconds[r["source"]].append(r["seconds"])
    cost = sum(1 + sum(seconds[r["source"]]) / len(seconds[r["source"]]) / 30 + (r["input_tokens"] + r["output_tokens"]) / 1e4 for r in runs)
    right = sum(r[verdict] for r in runs)
    return len(runs), right, f"{100 * right / cost:.2f}"


def test_the_three_results_follow_from_the_receipts(receipts):
    lines = {"**Recorded**": ("passed", ()), "Corrected grader": ("corrected", ()), "Without the two tasks": ("passed", FAULTY)}
    for start, (verdict, skip) in lines.items():
        cells = next(line for line in PAGE.splitlines() if line.startswith("| " + start)).replace("*", "").split("|")[2:5]
        found = [score(receipts, arm, verdict, skip) for arm in ("brain", "sqlite", "files")]
        assert [n for n, _, _ in found] == [1356 - len(skip)] * 3
        assert [cell.strip() for cell in cells] == [f"{right} right, {value}" for _, right, value in found], start
    changed = {(r["arm"], r["task"]) for r in receipts if r["stage"] == "final" and r["passed"] != r["corrected"]}
    again = [json.loads(line) for line in (FOLDER / "regraded.jsonl").open(encoding="utf-8")]
    names = {"first": "brain", "first:sqlite": "sqlite"}
    assert changed == {(names.get(r["arm"], r["arm"]), r["task"]) for r in again if r["corrected"] > r["recorded"]} and {task for _, task in changed} == FAULTY


def test_the_timed_tasks_are_as_the_page_says(receipts):
    timed = collections.defaultdict(set)
    for r in receipts:
        if r["stage"] == "quiet":
            timed[r["arm"]].add(r["task"])
    assert {arm: len(tasks) for arm, tasks in timed.items()} == dict(brain=47, sqlite=47, files=47, hatchery=47, none=47, mem0=35)
    third = {r["task"] for r in receipts if r["stage"] == "final" and r["arm"] == "told"}
    assert len(third) == 260 and len(third & timed["brain"]) == 18


def test_the_measured_version_comes_back_from_the_patch(tmp_path):
    base = subprocess.run(["git", "archive", "8c77d1c", "src/brain_cli"], cwd=ROOT, capture_output=True)
    if base.returncode:
        pytest.skip("needs the repository's history")
    subprocess.run(["tar", "x", "-C", tmp_path], input=base.stdout, check=True)
    subprocess.run(["git", "init", "-q", tmp_path], check=True)
    subprocess.run(["git", "apply", FOLDER / "measured.patch"], cwd=tmp_path, check=True)
    files = sorted((tmp_path / "src/brain_cli").iterdir())
    digest = hashlib.sha256(b"".join(path.name.encode() + b"\0" + path.read_bytes() for path in files)).hexdigest()
    assert re.search(r"sha256 of its files is `([0-9a-f]{64})`", PAGE).group(1) == digest


def grader(monkeypatch, tmp_path):
    import importlib.util
    import sys

    monkeypatch.setenv("NUMBER1_RUN", str(tmp_path))
    monkeypatch.syspath_prepend(str(ROOT / "bench/number1"))
    spec = importlib.util.spec_from_file_location("grade_number1", ROOT / "bench/number1/grade.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.modules.pop("claude_cli", None)
    return module


def test_the_grader_keeps_the_answer_and_hides_the_tool(monkeypatch, tmp_path):
    clean = grader(monkeypatch, tmp_path).clean
    link = "https://x.example/pages/view.action?pageId=20250926-metadata-model"
    assert clean(f"It is {link} (notes/2026-01-02.md:12).", link) == f"It is {link} ."
    assert clean("The branch is `feature/redux-setup`, see [[2026-01-02|January 2]].", "feature/redux-setup") == (
        "The branch is `feature/redux-setup`, see January 2.")
    assert clean("The branch is `feature/other`.", "feature/redux-setup") == "The branch is ."
    assert clean("They chose SQLite, says brain.", "SQLite, because it is one file") == "They chose SQLite, says notes."
    assert clean("They chose SQLite, says brain.", "a file format") == "They chose notes, says notes."
    assert clean("See setup.md:14 and other.md:3.", "setup.md") == "See setup.md:14 and ."


@pytest.mark.parametrize("reply, reference, shown", [
    ("Page ID: abc123", "abc123", "Page ID: abc123"), ("[[plans.md|the file]]", "plans.md", "plans.md (the file)"), ("[[plans.md]]", "plans.md", "plans.md"),
    ("[[feature/redux-setup|the branch]]", "feature/redux-setup", "feature/redux-setup (the branch)"), ("[[2026-01-02|January 2]]", "plans.md", "January 2"),
    ("HTTPS://site.test/brain/?pageId=abc123", "a link", "HTTPS://site.test/brain/?pageId=abc123"), ("It is docs/plans.md.", "plans.md", "It is docs/plans.md."),
    ("chunk 0123abcd says so", "plans.md", "says so"), ("Five, see notes/5.md:5", "5", "Five, see"),
    ("Page ID: abc123", "The correct ID is abc123.", "Page ID: abc123"), ("page #abc123", "Page abc123, not def456", "page #abc123"), ("chunk#0123abcd", "The chunk size", ""),
    ("Page ID: abc123", "abc123 and def456", "Page ID: abc123"), ("id=abc123", "It has the id_abc123", "id=abc123"),
    ("[[plans.md#intro|this]]", "plans.md", "plans.md#intro (this)"), ("[[plans.md:22|draft]]", "The plan is in plans.md.", "plans.md:22 (draft)"),
    ("[[docs/plans.md#intro|this]]", "See plans.md, line 3", "docs/plans.md#intro (this)"), ("[[plans.md#intro]]", "plans.md", "plans.md#intro"),
    ("See docs/plans.md:22-30.", "The plan is in plans.md.", "See docs/plans.md:22-30."), ("`feature/redux-setup`", "the branch redux-setup", "`feature/redux-setup`"),
    ("[[other.md#intro|this]]", "plans.md", "this"), ("[[other.md:22|draft]]", "plans.md", "draft")])
def test_the_grader_keeps_the_reference_answer_in_every_dress(monkeypatch, tmp_path, reply, reference, shown):
    assert grader(monkeypatch, tmp_path).clean(reply, reference) == shown


def test_the_patches_give_the_versions_that_were_checked(tmp_path):
    base = subprocess.run(["git", "archive", "8c77d1c", "src/brain_cli"], cwd=ROOT, capture_output=True)
    if base.returncode:
        pytest.skip("needs the repository's history")
    subprocess.run(["tar", "x", "-C", tmp_path], input=base.stdout, check=True)
    subprocess.run(["git", "init", "-q", tmp_path], check=True)
    subprocess.run(["git", "apply", FOLDER / "third-check.patch"], cwd=tmp_path, check=True)
    assert "one clear amount" in (tmp_path / "src/brain_cli/amounts.py").read_text(encoding="utf-8")


def test_the_checks_after_the_fixes_follow_from_their_receipts():
    rows = collections.defaultdict(list)
    for line in (FOLDER / "check-receipts.jsonl").open(encoding="utf-8"):
        rows[json.loads(line)["check"], json.loads(line)["version"]].append(json.loads(line))
    rows["fifth", "before"] = rows["repeat", "before"] = rows["fourth", "after"]
    for number, check in enumerate(("first", "second", "third", "fourth", "fifth", "repeat"), 1):
        tasks = {r["task"] for r in rows[check, "before"]}
        cells = [f"{x:,}" for x in (*(sum(r["passed"] for r in rows[check, version] if r["task"] in tasks) for version in ("before", "after")),
                                    *(round(sum(r["input_tokens"] + r["output_tokens"] for r in rows[check, version] if r["task"] in tasks) / 61)
                                      for version in ("before", "after")))]
        line = next(line for line in PAGE.splitlines() if re.match(rf"\| (?:\*\*)?{number}\. " if number < 6 else r"\| 5, run once more", line)).replace("*", "").split("|")
        assert len(tasks) == 61 and [line[i].strip() for i in (2, 3, 5, 6)] == cells
