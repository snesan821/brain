"""Write the task list and the shuffled job lists of the test: python plan.py. Seed 1223; looks at no result."""
import collections
import hashlib
import json
import os
import random
from pathlib import Path

RUN = Path(os.environ["NUMBER1_RUN"])
A_NOTES, B_NOTES = "lang21 langdesign triage21 ipfs18 optech21 optech24".split(), "triage23 ipfs19 optech19 optech23".split()
MEM0 = RUN / "mem0-histories.txt"


def read(path):
    return [json.loads(line) for line in Path(path).open()]


def main():
    a = read(RUN / "test-public.jsonl") + [t for name in A_NOTES for t in read(RUN / f"questions/n-{name}-tasks.jsonl")]
    b = read(RUN / "more-public.jsonl") + [t for name in B_NOTES for t in read(RUN / f"questions/n-{name}-tasks.jsonl")]
    assert len({t["id"] for t in a + b}) == len(a + b)
    for t in a + b:
        t["part"] = "A" if t in a else "B"
    text = "".join(json.dumps(t) + "\n" for t in a + b)
    (RUN / "tasks.jsonl").write_text(text)
    print("tasks", len(a), len(b), "histories", len({t["history"] for t in a}), len({t["history"] for t in b}), hashlib.sha256(text.encode()).hexdigest())
    rng = random.Random(1223)
    third = {t["id"] for t in rng.sample(a, len(a) // 3)}
    one = [(arm, t["id"]) for t in a for arm in ("first", "first:sqlite", "files")] + [(arm, t["id"]) for t in a if t["id"] in third for arm in ("hatchery", "none", "told")]
    rng.shuffle(one)
    # Part B goes history by history in a drawn order, so that a stop leaves whole histories.
    order = sorted({t["history"] for t in b})
    rng.shuffle(order)
    two = []
    for history in order:
        jobs = [(arm, t["id"]) for t in b if t["history"] == history for arm in ("first", "first:sqlite", "files")]
        rng.shuffle(jobs)
        two += jobs
    mem = [("mem0", t["id"]) for t in a if t["history"] in MEM0.read_text().split()]
    rng.shuffle(mem)
    # The quiet pass: tasks of A by source, every arm on each task before the next task, in a drawn order.
    quiet, groups = [], collections.defaultdict(list)
    for t in a:
        if t["history"][0] == "e" or t["history"] in MEM0.read_text().split():
            groups[t["source"]].append(t["id"])
    tasks = [t for source, count in {"EverMemBench": 12, "Memora": 10, "PersonaMem-v2": 14, "Work notes": 12}.items() for t in rng.sample(groups[source], count)]
    rng.shuffle(tasks)
    for task in tasks:
        arms = ["first", "first:sqlite", "files", "hatchery", "none"] + ["mem0"] * (task[0] != "e")
        quiet += [(arm, task) for arm in rng.sample(arms, len(arms))]
    for name, jobs in dict(one=one, two=two, mem0=mem, quiet=quiet).items():
        (RUN / f"jobs-{name}.txt").write_text("".join(f"{arm} {task}\n" for arm, task in jobs))
        print(name, len(jobs))


main()
