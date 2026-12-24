"""Checks beside the registered tables: ranges with loading, without Memora, with and without vectors, and the timing pass. python extra.py"""
import collections
import json
import sqlite3

import numpy as np

import tables
from tables import RUN, Comparison, load

rows, quiet = load("final"), load("quiet", graded=False)
speed = json.loads((RUN / "loading.json").read_text())
unembedded = set()  # histories to charge for indexing alone
receipt = lambda h: json.loads((RUN / f"stores/mem0/{h}.json").read_text())


def ranges(arms, keys, title, loading=False):
    c = Comparison(rows, quiet, arms, keys)
    names, inside = np.unique(c.history, return_inverse=True)
    per = np.array([[(receipt(h)["llm_input_tokens"] + receipt(h)["llm_output_tokens"]) / 1e4 if a == "mem0" else speed["passages"].get(h, 0) * speed.get("sqlite" if a == "brain" and h in unembedded else a, 0) / 30
                     for h in names] for a in arms]) * loading
    rng, gaps, rates = np.random.default_rng(1222), [], []
    for _ in range(tables.ROUNDS):
        times = np.bincount(rng.integers(0, len(names), len(names)), minlength=len(names))
        score = c.score(times[inside].astype(float), rng, extra=per @ times)
        gaps.append(score[0] - score[1:])
        weight = times[inside]
        rate = 100 * c.passed @ weight / weight.sum()
        rates.append(rate[0] - rate[1:])
    now = c.score(extra=per.sum(1))
    print(f"\n{title}: {len(c.keys)} tasks, {len(names)} histories; {arms[0]} {now[0]:.2f}, {c.passed[0].sum():.0f} right")
    for i, a in enumerate(arms[1:]):
        print(f"  {a} {now[i + 1]:.2f}, {c.passed[i + 1].sum():.0f} right; score gap {now[0] - now[i + 1]:+.2f} ({tables.span(np.array(gaps)[:, i])}), right answers per 100 "
              f"{100 * (c.passed[0].mean() - c.passed[i + 1].mean()):+.2f} ({tables.span(np.array(rates)[:, i])})")


three = ["brain", "sqlite", "files"]
every, some = set(rows["brain"]), set(rows["mem0"])
ranges(three, every, "With loading", True)
ranges(["brain", "mem0"], some, "With loading (Mem0: tokens only)", True)
memora = {k for k in every if rows["brain"][k]["source"] == "Memora"}
ranges(three, every - memora, "Without Memora")
ranges(["brain", "mem0"], some - memora, "Without Memora")


def count(history, table):
    db = sqlite3.connect(f"file:{RUN}/stores/brain/{history}/index.sqlite3?mode=ro&immutable=1", uri=True)
    return db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


# 17 histories had no vectors: there Brain ranked by words alone, and said so to the agent.
histories = {k: rows["brain"][k]["history"] for k in every}
bare = {h for h in set(histories.values()) if not count(h, "vectors")}
words = {k for k in every if histories[k] in bare}
print("\nhistories without vectors:", len(bare), sorted(bare), "tasks", len(words), "passages", sum(count(h, "chunks") for h in bare))
ranges(three, every - words, "With vectors")
ranges(three, words, "Without vectors")
unembedded |= bare
ranges(three, every, "With loading, embedding charged only where it ran", True)
print("\ntimed tasks by tool and source:", {a: dict(collections.Counter(r["source"] for r in runs.values())) for a, runs in quiet.items()})
for a in ("brain", "sqlite", "files", "mem0"):
    print(a, "calls a task", round(np.mean([len(r["calls"]) for r in rows[a].values()]), 2), "turns", round(np.mean([r["turns"] or 0 for r in rows[a].values()]), 2))
kinds = [any('"every"' in line for line in next((RUN / "runs/final/first" / k.replace("/", "_")).glob("try-*")).joinpath("events.jsonl").open() if '"tool_use"' in line) for k in rows["brain"]]
print("brain runs that used every:", sum(kinds), "of", len(kinds))
