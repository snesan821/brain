"""The numbers behind RESULTS-NUMBER1.md: python tables.py. Reads runs/, grades and the loading receipts, writes receipts.jsonl."""
import json
from pathlib import Path

import stats
from stats import RUN

HERE = Path(__file__).parent
FULL = ["brain", "sqlite", "hatchery", "files", "none", "gbrain"]
FAULTY = {f"n-goals/{x}" for x in "10 11 12 13 14 15 32 34".split()}


def loading(arm, histories):
    """Seconds, model tokens and model calls spent on loading. SQLite uses Brain's index but needs no vectors; files need nothing."""
    total = dict(seconds=0, tokens=0, calls=0)
    for history in histories:
        file = RUN / f"stores/{arm}/{history}.json"
        if file.exists():
            r = json.loads(file.read_text())
            total["seconds"] += r["seconds"]
            total["tokens"] += r["llm_input_tokens"] + r["llm_output_tokens"]
            total["calls"] += r["llm_calls"]
    return total


def table(rows, arms, keys, title):
    keys = sorted(keys)
    history = {k: rows[arms[0]][k]["history"] for k in keys}
    task, whole = stats.ranges(rows, arms, keys, lambda k: k, "brain"), stats.ranges(rows, arms, keys, history.get, "brain")
    print(f"\n### {title}: {len(keys)} tasks, {len(set(history.values()))} histories\n")
    print("| Tool | Passed | Tokens a task | Seconds | Calls | Combined (95%) | Brain minus it, by task | by history | Passes per 100, Brain minus it | "
          "Loading: calls, tokens, seconds | Combined with loading | with loading tokens only |\n|" + " --- |" * 12)
    for a in sorted(arms, key=lambda a: -stats.combined([rows[a][k] for k in keys])):
        part = [rows[a][k] for k in keys]
        n, passed, seconds, tokens = len(part), sum(r["passed"] for r in part), sum(r["seconds"] for r in part), sum(r["tokens"] for r in part)
        cost = loading(a, set(history.values()))
        low, high = task["score", a]
        gap = [""] * 3 if a == "brain" else ["{:+.2f} ({:+.2f} to {:+.2f})".format(
            stats.combined([rows["brain"][k] for k in keys]) - stats.combined(part), *task["score difference", a]),
            "{:+.2f} to {:+.2f}".format(*whole["score difference", a]),
            "{:+.1f} ({:+.1f} to {:+.1f})".format(100 * (sum(rows["brain"][k]["passed"] for k in keys) - passed) / n, *task["rate difference", a])]
        both = 100 * passed / (n + (seconds + cost["seconds"]) / 30 + (tokens + cost["tokens"]) / 1e4)
        only = 100 * passed / (n + seconds / 30 + (tokens + cost["tokens"]) / 1e4)
        print(f"| {a} | {passed} ({100 * passed / n:.1f}%) | {tokens / n:,.0f} | {seconds / n:.2f} | {sum(len(r['calls']) for r in part) / n:.1f} "
              f"| {stats.combined(part):.2f} ({low:.2f} to {high:.2f}) | {gap[0]} | {gap[1]} | {gap[2]} | {cost['calls']:,}, {cost['tokens']:,}, {cost['seconds']:,.0f} | {both:.2f} | {only:.2f} |")


def main():
    rows = stats.load("main")
    everything = set(rows["brain"])
    subset = set(rows["mem0"])
    table(rows, FULL, everything, "All tasks")
    table(rows, list(rows), subset, "Subset, all tools")
    table(rows, FULL, everything - FAULTY, "All tasks without the eight faulty ones")
    table(rows, list(rows), subset - FAULTY, "Subset without the eight faulty ones")
    if (RUN / "runs/second").exists():
        second = stats.load("second")
        keys = set.intersection(*(set(second[a]) for a in second))
        table(second, list(second), keys, "Second look")
        pooled = {a: {**{k: rows[a][k] for k in subset}, **{k: second[a][k] for k in keys}} for a in ("brain", "mem0")}
        table(pooled, ["brain", "mem0"], subset | keys, "Subset and second look together")
        table(pooled, ["brain", "mem0"], (subset | keys) - FAULTY, "The same without the eight faulty tasks")
    print("\n### Memora with other pass marks, all 60 tasks, and mean FAMA")
    for a in FULL:
        part = [r for r in rows[a].values() if r["source"] == "Memora"]
        scores = [r["score"] or 0 for r in part]
        print(a, {mark: sum(s >= mark - 1e-9 for s in scores) for mark in (0.5, 0.6, 0.75, 1)}, round(sum(scores) / len(scores), 3))
    with (HERE / "receipts.jsonl").open("w") as out:
        for stage in ("main", "sonnet", "second"):
            for arm, part in sorted(stats.load(stage).items()):
                for key, r in sorted(part.items()):
                    print(json.dumps(dict(stage=stage, arm=arm, task=key, source=r["source"], kind=r["kind"], history=r["history"], passed=r["passed"],
                                          fama=r["score"], seconds=round(r["seconds"], 2), input_tokens=r["usage"]["input_tokens"],
                                          output_tokens=r["usage"]["output_tokens"], calls=len(r["calls"]))), file=out)


if __name__ == "__main__":
    main()
