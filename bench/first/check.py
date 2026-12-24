"""Did the fixes after the test hurt? python check.py draw | again | last | fourth | fifth | report

draw takes 61 of the 340 practice tasks (60 by the share of each source, rounded) with seed 1226, and writes jobs-check.txt: both
versions of Brain on every task, in one shuffled order. again takes 61 others with seed 1227 and writes jobs-again.txt: both versions
on these, and the version after once more on the first 61. last takes 61 more with seed 1228 and writes jobs-last.txt, both versions
on these. The version after was changed between the three (PROTOCOL-FIRST.md). fourth takes 61 more with seed 1229 and writes
jobs-fourth.txt: the version of the third check and the one after the second review. fifth
takes these 61 from jobs-fourth.txt for the version after the third review alone and writes jobs-fifth.txt;
stage repeat ran that list once more. report (needs numpy) prints passes, tokens and ranges and writes check-receipts.jsonl.
"""
import collections
import json
import os
import random
import sys
from pathlib import Path

import numpy as np

RUN = Path(os.environ["NUMBER1_RUN"])
ARMS = {"first": "before", "first:fixed": "after"}
SECOND = {"first:fixed": "before", "first:again": "after"}  # in the fourth check


def draw(rng, used=()):
    groups = collections.defaultdict(list)
    for task in map(json.loads, (RUN / "practice.jsonl").open()):
        groups[task["source"]].append(task["id"])
    total = sum(map(len, groups.values()))
    return [task for source in sorted(groups) for task in
            rng.sample([task for task in groups[source] if task not in used], round(60 * len(groups[source]) / total))]


def write(name, jobs, rng):
    rng.shuffle(jobs)
    (RUN / name).write_text("".join(f"{arm} {task}\n" for arm, task in jobs))
    print(name, len(jobs), "runs")


def first():
    rng = random.Random(1226)
    write("jobs-check.txt", [(arm, task) for task in draw(rng) for arm in ARMS], rng)


def again():
    old, rng = draw(random.Random(1226)), random.Random(1227)
    write("jobs-again.txt", [(arm, task) for task in draw(rng, old) for arm in ARMS] + [("first:fixed", task) for task in old], rng)


def last():
    one = draw(random.Random(1226))
    two, rng = draw(random.Random(1227), one), random.Random(1228)
    write("jobs-last.txt", [(arm, task) for task in draw(rng, one + two) for arm in ARMS], rng)


def fourth():
    one = draw(random.Random(1226))
    two = draw(random.Random(1227), one)
    three, rng = draw(random.Random(1228), one + two), random.Random(1229)
    write("jobs-fourth.txt", [(arm, task) for task in draw(rng, one + two + three) for arm in SECOND], rng)


def fifth():
    jobs = [line.split() for line in (RUN / "jobs-fourth.txt").read_text().splitlines()]
    (RUN / "jobs-fifth.txt").write_text("".join(f"first:rows {task}\n" for arm, task in jobs if arm == "first:again"))


def runs(stage, arms=ARMS):
    rows = collections.defaultdict(dict)
    for path in (RUN / "runs" / stage).glob("*/*/result.json"):
        run, grade = json.loads(path.read_text()), json.loads((path.parent / "grade.json").read_text())
        rows[arms[run["arm"]]][run["task"]] = dict(source=run["source"], kind=run["kind"], calls=len(run["calls"]), passed=grade["passed"], fama=grade.get("score"),
                                                   input_tokens=run["usage"]["input_tokens"], output_tokens=run["usage"]["output_tokens"])
    return rows


def compare(title, before, after):
    assert before.keys() == after.keys()
    print("\n" + title)
    for source in ["", *sorted({row["source"] for row in before.values()})]:
        keys = [key for key in before if source in ("", before[key]["source"])]
        for name, arm in (("before", before), ("after", after)):
            tokens = [arm[key]["input_tokens"] + arm[key]["output_tokens"] for key in keys]
            print(source or "all", name, len(keys), "tasks, right", sum(arm[key]["passed"] for key in keys), "tokens a task", round(sum(tokens) / len(keys)),
                  "calls a task", round(sum(arm[key]["calls"] for key in keys) / len(keys), 2))
    keys, rng = sorted(before), np.random.default_rng(1222)
    drawn = rng.integers(0, len(keys), (10000, len(keys)))
    tokens = np.array([sum(sign * arm[key][kind] for sign, arm in ((-1, before), (1, after)) for kind in ("input_tokens", "output_tokens")) for key in keys])
    right = np.array([after[key]["passed"] - before[key]["passed"] for key in keys])
    for name, gaps, unit in (("right", right[drawn].sum(1), right.sum()), ("tokens a task", tokens[drawn].mean(1), tokens.mean())):
        low, high = np.quantile(gaps, [0.025, 0.975])
        print(f"after minus before, {name}: {unit:+,.0f} ({low:+,.0f} to {high:+,.0f}), 95% by task, 10,000 resamples, seed 1222")
    print("median difference in tokens:", f"{np.median(tokens):+,.0f}")
    print("only before right:", sorted(key for key in before if before[key]["passed"] > after[key]["passed"]))
    print("only after right:", sorted(key for key in before if after[key]["passed"] > before[key]["passed"]))


def report():
    one, two, three, four = runs("check"), runs("again"), runs("last"), runs("fourth", SECOND)
    five, six = (runs(stage, {"first:rows": "after"}) for stage in ("fifth", "repeat"))
    old = {key: run for key, run in two["after"].items() if key in one["before"]}
    new = {key: run for key, run in two["after"].items() if key not in one["before"]}
    compare("First check: 61 tasks, the fixes with their first tool text", one["before"], one["after"])
    compare("Second check: 61 other tasks, the fixes with the measured tool text", two["before"], new)
    compare("The first 61 tasks again, that same version", one["before"], old)
    compare("Third check: 61 more tasks, the version after the first review", three["before"], three["after"])
    compare("Fourth check: 61 more tasks, that version and the one after the second review", four["before"], four["after"])
    compare("Fifth check: the same 61 tasks, the version after the second review and the one after the third", four["after"], five["after"])
    compare("Fifth check, repeated", four["after"], six["after"])
    compare("Fifth check, repeated, against the version after the first review", four["before"], six["after"])
    with (Path(__file__).parent / "check-receipts.jsonl").open("w") as out:
        for stage, rows in (("first", one), ("second", two), ("third", three), ("fourth", four), ("fifth", five), ("repeat", six)):
            for name in sorted(rows, reverse=True):
                for key in sorted(rows[name]):
                    print(json.dumps(dict(check=stage, version=name, task=key, **rows[name][key])), file=out)


if __name__ == "__main__":
    dict(draw=first, again=again, last=last, fourth=fourth, fifth=fifth, report=report)[sys.argv[1]]()
