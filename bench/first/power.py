"""How many histories settle a comparison? Uses the runs of the last test (its receipts), no new run.

A test is made by drawing histories of the last test with replacement, by source, and tasks inside each, for the planned numbers of
histories and tasks. The gap between Brain and a rival is set to a given size by turning random misses into passes. Shown is how often the 95%
range by history then stays above zero.
"""
import collections
import json
import sys
from pathlib import Path

import numpy as np

ROWS = collections.defaultdict(dict)
for line in (Path(__file__).parent.parent / "number1/receipts.jsonl").read_text().splitlines():
    r = json.loads(line)
    if r["stage"] in ("main", "second"):
        ROWS[r["stage"], r["arm"]][r["task"]] = r
rng = np.random.default_rng(1223)


def value(total):
    return 100 * total[..., 1] / (total[..., 0] + total[..., 2] / 30 + total[..., 3] / 1e4)


def simulate(rival, plan, extra, cheaper, stages, rounds=300, passes=False):
    pools = collections.defaultdict(lambda: collections.defaultdict(list))
    for stage in stages:
        for task, r in ROWS[stage, rival].items():
            b = ROWS[stage, "brain"][task]
            pools[r["source"]][r["history"]].append([[1, x["passed"], x["seconds"], x["input_tokens"] + x["output_tokens"]] for x in (b, r)])
    won = 0
    for _ in range(rounds):
        units = []
        for source, (count, tasks) in plan.items():
            names = list(pools[source])
            for name in rng.choice(names, count):
                rows = np.array(pools[source][name], float)[rng.integers(0, len(pools[source][name]), tasks)]
                lift = (rows[:, 0, 1] == 0) & (rng.random(tasks) < extra)
                rows[lift, 0, 1] = 1
                rows[:, 0, 3] *= cheaper
                units.append(rows.sum(0))
        units = np.array(units)
        weight = rng.multinomial(len(units), np.ones(len(units)) / len(units), 1000)
        total = np.einsum("bu,uak->bak", weight, units)
        gap = total[:, 0, 1] / total[:, 0, 0] - total[:, 1, 1] / total[:, 1, 0] if passes else value(total[:, 0]) - value(total[:, 1])
        won += np.quantile(gap, 0.025) > 0
    return won / rounds


if __name__ == "__main__":
    small = {"Memora": (8, 15), "PersonaMem-v2": (30, 8), "Work notes": (6, 30)}
    for name, plan in (("44 histories, 540 tasks", small), ("half of it", {k: (max(1, a // 2), b) for k, (a, b) in small.items()})):
        for extra, cheaper in ((0, 1), (0, 0.8), (0, 0.65), (0.1, 0.65)):
            print("against Mem0,", name, f"| misses turned {extra:.0%}, tokens x {cheaper}: settled in {simulate('mem0', plan, extra, cheaper, ('main', 'second')):.0%}")
    big = dict(small, EverMemBench=(3, 80))
    for extra in (0.1, 0.2, 0.3):
        print(f"passes against plain files, 47 histories, 780 tasks | misses turned {extra:.0%}: settled in {simulate('files', big, extra, 1, ('main',), passes=True):.0%}")
