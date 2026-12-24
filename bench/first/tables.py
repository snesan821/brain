"""The tables of RESULTS-FIRST.md and receipts.jsonl: python tables.py [STAGE QUIET]. Needs numpy. The rules are in PROTOCOL-FIRST.md.

The registered tables use the verdicts as they were recorded. regraded.jsonl holds the verdicts that the corrected grader changed
(regrade.py); the first three lines printed compare the recorded result, the corrected one and the one without these tasks.
"""
import collections
import json
import os
import re
import sys
from pathlib import Path

import numpy as np

RUN = Path(os.environ["NUMBER1_RUN"])
STAGE, QUIET = (sys.argv[1:] + ["final", "quiet"][len(sys.argv) - 1:])[:2]
NAMES = {"first": "brain", "first:sqlite": "sqlite"}
ROUNDS = 10000
REGRADED = Path(__file__).parent / "regraded.jsonl"
SOURCES = ["EverMemBench", "Memora", "PersonaMem-v2", "Work notes"]
PLACE = {"langdesign": "rust-lang", "lang21": "rust-lang", "triage21": "rust-compiler", "triage23": "rust-compiler", "ipfs18": "ipfs", "ipfs19": "ipfs"}


def person(history):
    """The person, company or repository behind a history."""
    kind, _, name = history.partition("-")
    return PLACE.get(name, "optech") if kind == "n" else name if kind in "mwq" else history


def load(stage, graded=True):
    rows = collections.defaultdict(dict)
    for path in (RUN / "runs" / stage).glob("*/*/result.json"):
        if ".loud" in path.parent.name or graded and not (path.parent / "grade.json").exists():
            continue
        run = json.loads(path.read_text())
        grade = json.loads((path.parent / "grade.json").read_text()) if graded else {}
        rows[NAMES.get(run["arm"], run["arm"])][run["task"]] = dict(
            run, passed=grade.get("passed"), fama=grade.get("score"), tokens=run["usage"]["input_tokens"] + run["usage"]["output_tokens"])
    return rows


class Comparison:
    """Tools on the tasks that all of them ran. Seconds are the means of the quiet pass by tool and source, or None."""

    def __init__(self, rows, quiet, arms, keys):
        self.arms, self.keys = arms, sorted(keys)
        first = rows[arms[0]]
        self.source = np.array([SOURCES.index(first[k]["source"]) for k in self.keys])
        self.history = [first[k]["history"] for k in self.keys]
        self.passed = np.array([[rows[a][k]["passed"] for k in self.keys] for a in arms], float)
        self.tokens = np.array([[rows[a][k]["tokens"] for k in self.keys] for a in arms], float)
        self.quiet = None
        if quiet:
            self.quiet = []  # by source: tools x quiet tasks
            for source in SOURCES:
                shared = sorted(set.intersection(*({k for k, r in quiet[a].items() if r["source"] == source} for a in arms)))
                self.quiet.append(np.array([[quiet[a][k]["seconds"] for k in shared] for a in arms]))

    def seconds(self, rng=None):
        """Tools x sources."""
        out = np.zeros((len(self.arms), len(SOURCES)))
        for s, sample in enumerate(self.quiet or []):
            if sample.size:
                out[:, s] = sample[:, rng.integers(0, sample.shape[1], sample.shape[1])].mean(1) if rng else sample.mean(1)
        return out

    def score(self, weight=None, rng=None, per_second=1 / 30, per_token=1e-4, extra=None):
        weight = np.ones(len(self.keys)) if weight is None else weight
        time = self.seconds(rng) @ np.bincount(self.source, weight, len(SOURCES))
        cost = weight.sum() + time * per_second + self.tokens @ weight * per_token + (0 if extra is None else extra)
        return 100 * self.passed @ weight / cost

    def draws(self, unit):
        """Score and passes per 100 of every resample, by task, history or person."""
        labels = {"task": self.keys, "history": self.history, "person": [person(h) for h in self.history]}[unit]
        _, inside = np.unique(labels, return_inverse=True)
        rng, scores, rates = np.random.default_rng(1222), [], []
        for _ in range(ROUNDS):
            times = np.bincount(rng.integers(0, inside.max() + 1, inside.max() + 1), minlength=inside.max() + 1)
            weight = times[inside].astype(float)
            scores.append(self.score(weight, rng))
            rates.append(100 * self.passed @ weight / weight.sum())
        return np.array(scores), np.array(rates)


def corrected(rows):
    """The runs with the verdicts of the corrected grader."""
    rows = {arm: {key: dict(run) for key, run in runs.items()} for arm, runs in rows.items()}
    for line in map(json.loads, REGRADED.open()):
        arm = NAMES.get(line["arm"], line["arm"])
        assert rows[arm][line["task"]]["passed"] == line["recorded"]
        rows[arm][line["task"]]["passed"] = line["corrected"]
    return rows


def side_by_side(rows, quiet, arms, keys, title):
    """The recorded result, the corrected one, and the one without the tasks whose right answers the grader had cut."""
    faulty = {json.loads(line)["task"] for line in REGRADED.open()}
    print(f"\n### {title}: recorded, corrected, without the faulty tasks\n")
    for name, runs, chosen in (("recorded", rows, keys), ("corrected", corrected(rows), keys), ("without", rows, keys - faulty)):
        c = Comparison(runs, quiet, arms, chosen)
        score, (scores, rates) = c.score(), c.draws("history")
        print(f"{name}, {len(chosen)} tasks: " + "; ".join(f"{a} {p:.0f} right, {v:.2f}" for a, p, v in zip(arms, c.passed.sum(1), score)))
        print("  Brain minus each, score: " + "; ".join(f"{a} {score[0] - score[i]:+.2f} ({span(scores[:, 0] - scores[:, i])})" for i, a in enumerate(arms) if i))
        print("  Brain minus each, right per 100: " + "; ".join(
            f"{a} {100 * (c.passed[0].mean() - c.passed[i].mean()):+.2f} ({span(rates[:, 0] - rates[:, i])})" for i, a in enumerate(arms) if i))


def span(values):
    low, high = np.quantile(values, [0.025, 0.975])
    return f"{low:+.2f} to {high:+.2f}"


def show(c, title, loading):
    n = len(c.keys)
    print(f"\n### {title}: {n} tasks, {len(set(c.history))} histories, {len({person(h) for h in c.history})} people, companies and repositories\n")
    draws = {unit: c.draws(unit) for unit in ("task", "history", "person")}
    score, time = c.score(), c.seconds() @ np.bincount(c.source, minlength=len(SOURCES)) / n
    print("| Tool | Right answers | Tokens a task | Seconds, quiet pass | Score (95% by history) | Brain minus it: score | by task | **by history** | by person | "
          "Right answers per 100, Brain minus it | by task | **by history** | by person | With loading |\n|" + " --- |" * 14)
    extra = np.array([loading(a, set(c.history)) for a in c.arms])
    loaded = c.score(extra=extra)
    for i in np.argsort(-score):
        line = [c.arms[i], f"{c.passed[i].sum():.0f} ({100 * c.passed[i].mean():.1f}%)", f"{c.tokens[i].mean():,.0f}", f"{time[i]:.1f}",
                f"{score[i]:.2f} ({span(draws['history'][0][:, i]).replace('+', '')})"]
        for kind, value in ((0, score), (1, 100 * c.passed.mean(1))):
            line += [""] * 4 if i == 0 else [f"{value[0] - value[i]:+.2f}"] + [span(draws[u][kind][:, 0] - draws[u][kind][:, i]) for u in ("task", "history", "person")]
        print("| " + " | ".join(line + [f"{loaded[i]:.2f}"]) + " |")
    print("\nBy source, score (right answers):")
    for s, source in enumerate(SOURCES):
        weight = (c.source == s).astype(float)
        if weight.sum():
            print(f"- {source}, {weight.sum():.0f}: " + ", ".join(f"{a} {v:.1f} ({p:.0f})" for a, v, p in zip(c.arms, c.score(weight), c.passed @ weight)))
    print("\nSeconds x, tokens x: score")
    for x, y in ((.5, .5), (.5, 1), (.5, 2), (1, .5), (1, 1), (1, 2), (2, .5), (2, 1), (2, 2)):
        print(f"- {x}, {y}: " + ", ".join(f"{a} {v:.1f}" for a, v in zip(c.arms, c.score(per_second=x / 30, per_token=y * 1e-4))))


def main():
    rows = load(STAGE)
    quiet = load(QUIET, graded=False) if (RUN / "runs" / QUIET).exists() else None
    speed = json.loads((RUN / "loading.json").read_text()) if (RUN / "loading.json").exists() else {}

    def loading(arm, histories):
        """What loading adds under the fraction bar: seconds / 30 + tokens / 10,000. Mem0's seconds were measured under load and are left out."""
        if arm == "mem0":
            receipts = [json.loads((RUN / f"stores/mem0/{h}.json").read_text()) for h in histories]
            return sum(r["llm_input_tokens"] + r["llm_output_tokens"] for r in receipts) / 1e4
        return sum(speed.get("passages", {}).get(h, 0) for h in histories) * speed.get(arm, 0) / 30

    part = {json.loads(line)["id"]: json.loads(line)["part"] for line in (RUN / "tasks.jsonl").open()}
    three = ["brain", "sqlite", "files"]
    both = set.intersection(*(set(rows[a]) for a in three))
    waiting = collections.Counter(r["history"] for a in three for k, r in rows[a].items() if k not in both)
    print("not finished by all three:", dict(waiting))
    if STAGE == "final" and REGRADED.exists():
        side_by_side(rows, quiet, three, both, "All tasks")
        for title, more in (("Where Mem0 is loaded", ["mem0"]), ("A third of part A", ["hatchery", "none", "told"])):
            arms = three + more
            timed = {a: quiet["files" if a == "told" else a] for a in arms}  # told was not timed: it gets the seconds of files
            side_by_side(rows, timed, arms, set.intersection(*(set(rows[a]) for a in arms)), title)
    show(Comparison(rows, quiet, three, both), "Parts A and B", loading)
    show(Comparison(rows, quiet, three, {k for k in both if part[k] == "A"}), "Part A alone", loading)
    for title, more in (("Where Mem0 is loaded", ["mem0"]), ("A third of part A", ["hatchery", "none", "told"])):
        if all(rows[a] for a in more):
            arms = three + more
            timed = quiet and {a: quiet["files" if a == "told" else a] for a in arms}
            show(Comparison(rows, timed, arms, set.intersection(*(set(rows[a]) for a in arms))), title, loading)
    print("\n### Memora with other pass marks, right answers of", len([k for k in both if rows["brain"][k]["source"] == "Memora"]))
    for a in three:
        scores = [rows[a][k]["fama"] or 0 for k in both if rows[a][k]["source"] == "Memora"]
        print(f"- {a}: " + ", ".join(f"{mark}: {sum(s >= mark - 1e-9 for s in scores)}" for mark in (0.5, 0.6, 0.75, 1)) + f"; mean {np.mean(scores):.3f}")
    print("\n### By kind, right answers of brain, sqlite, files")
    kinds = collections.defaultdict(list)
    for k in both:
        kinds[rows["brain"][k]["source"], rows["brain"][k]["kind"]].append(k)
    for (source, kind), keys in sorted(kinds.items()):
        print(f"- {source}, {kind}, {len(keys)}: " + ", ".join(str(sum(rows[a][k]["passed"] for k in keys)) for a in three))
    print("\ncrashed runs:", {a: sum(bool(r.get("crashed")) for r in part_.values()) for a, part_ in rows.items()})
    again = corrected(rows) if REGRADED.exists() else rows
    with (Path(__file__).parent / "receipts.jsonl").open("w") as out:
        for stage, data in (("final", rows), ("quiet", quiet or {})):
            for arm, runs in sorted(data.items()):
                for key, r in sorted(runs.items()):
                    line = dict(stage=stage, arm=arm, task=key, source=r["source"], kind=r["kind"], history=r["history"], calls=len(r["calls"]),
                                input_tokens=r["usage"]["input_tokens"], output_tokens=r["usage"]["output_tokens"])
                    line |= dict(passed=r["passed"], corrected=again[arm][key]["passed"], fama=r["fama"], part=part[key], loud_seconds=round(r["seconds"], 2)) if stage == "final" else dict(seconds=round(r["seconds"], 2))
                    print(json.dumps(line), file=out)


if __name__ == "__main__":
    main()
