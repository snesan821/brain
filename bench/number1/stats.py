"""The tables: python stats.py STAGE [--first brain] [--tasks FILE] [--loading]. Combined score as registered on December 21."""
import argparse
import collections
import json
import os
import random
from pathlib import Path

RUN = Path(os.environ.get("NUMBER1_RUN", "number1-run")).resolve()
ROUNDS = 10000


def combined(rows, per_second=1 / 30, per_token=1 / 10000):
    n = len(rows)
    return 100 * sum(r["passed"] for r in rows) / (n + sum(r["seconds"] for r in rows) * per_second + sum(r["tokens"] for r in rows) * per_token)


def load(stage):
    rows = collections.defaultdict(dict)
    for path in sorted((RUN / "runs" / stage).glob("*/*/result.json")):
        run = json.loads(path.read_text())
        file = path.parent / "grade.json"
        if not file.exists():
            continue
        grade = json.loads(file.read_text())
        rows[run["arm"]][run["task"]] = dict(run, tokens=run["usage"]["input_tokens"] + run["usage"]["output_tokens"], passed=grade["passed"],
                                             score=grade.get("score"))
    return rows


def draws(keys, group, seed=1222):
    """The same resamples for every arm and comparison: lists of tasks, drawn by task or by whole history."""
    rng, units = random.Random(seed), collections.defaultdict(list)
    for key in keys:
        units[group(key)].append(key)
    units = list(units.values())
    for _ in range(ROUNDS):
        yield [key for unit in rng.choices(units, k=len(units)) for key in unit]


def interval(values):
    values = sorted(values)
    return values[int(0.025 * len(values))], values[int(0.975 * len(values))]


def ranges(rows, arms, keys, group, first=None):
    """95% ranges of the combined score and of passes, per arm and for the first arm minus each other."""
    import numpy
    index = {key: i for i, key in enumerate(keys)}
    data = {a: numpy.array([[rows[a][k]["passed"], rows[a][k]["seconds"], rows[a][k]["tokens"]] for k in keys], float) for a in arms}
    out = collections.defaultdict(list)
    for sample in draws(keys, group):
        weight = numpy.bincount([index[k] for k in sample], minlength=len(keys))
        score, rate = {}, {}
        for a in arms:
            passed, seconds, tokens = weight @ data[a]
            score[a] = 100 * passed / (len(sample) + seconds / 30 + tokens / 10000)
            rate[a] = 100 * passed / len(sample)
        for a in arms:
            out["score", a].append(score[a])
            if first and a != first:
                out["score difference", a].append(score[first] - score[a])
                out["rate difference", a].append(rate[first] - rate[a])
    return {key: interval(values) for key, values in out.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage")
    parser.add_argument("--first", default="brain")
    parser.add_argument("--only", help="file with one task id per line")
    parser.add_argument("--fama", type=float, help="another pass mark for Memora")
    parser.add_argument("--arms", nargs="+")
    args = parser.parse_args()
    rows = load(args.stage)
    if args.arms:
        rows = {a: rows[a] for a in args.arms}
    if args.only:
        wanted = set(Path(args.only).read_text().split())
        rows = {a: {k: r for k, r in part.items() if k in wanted} for a, part in rows.items()}
    if args.fama is not None:
        for part in rows.values():
            for r in part.values():
                if r["score"] is not None:
                    r["passed"] = r["score"] >= args.fama - 1e-9
    arms = sorted(rows, key=lambda a: -combined(list(rows[a].values())))
    keys = sorted(set.intersection(*(set(rows[a]) for a in arms)))
    print(f"{len(keys)} tasks finished by all; per arm {({a: len(rows[a]) for a in arms})}")
    sources = {k: rows[arms[0]][k]["source"] for k in keys}
    history = {k: rows[arms[0]][k]["history"] for k in keys}
    by_task = ranges(rows, arms, keys, lambda k: k, args.first)
    by_history = ranges(rows, arms, keys, history.get, args.first)
    for a in arms:
        part = [rows[a][k] for k in keys]
        n, line = len(part), ""
        if a != args.first:
            line = "  first minus this: {:+.2f} to {:+.2f} by task, {:+.2f} to {:+.2f} by history; passes per 100 {:+.1f} to {:+.1f}".format(
                *by_task["score difference", a], *by_history["score difference", a], *by_task["rate difference", a])
        print("{:12} passed {:3} ({:.1f}%) tokens {:7,.0f} seconds {:5.2f} calls {:.2f} crashed {} combined {:5.2f} ({:.2f} to {:.2f}){}".format(
            a, sum(r["passed"] for r in part), 100 * sum(r["passed"] for r in part) / n, sum(r["tokens"] for r in part) / n,
            sum(r["seconds"] for r in part) / n, sum(len(r["calls"]) for r in part) / n, sum(bool(r.get("crashed")) for r in part),
            combined(part), *by_task["score", a], line))
    print("\nby source: combined (passed/of)")
    for source in sorted(set(sources.values())):
        group = [k for k in keys if sources[k] == source]
        print(f"{source:14}", "  ".join(f"{a} {combined([rows[a][k] for k in group]):.1f} ({sum(rows[a][k]['passed'] for k in group)}/{len(group)})" for a in arms))
    print("\nweights: seconds x, tokens x -> order")
    for s in (0.5, 1, 2):
        for t in (0.5, 1, 2):
            order = sorted(((combined([rows[a][k] for k in keys], s / 30, t / 10000), a) for a in arms), reverse=True)
            print(s, t, "  ".join(f"{a} {value:.1f}" for value, a in order))


if __name__ == "__main__":
    main()
