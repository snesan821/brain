"""Draw judged grades to read by hand: python audit.py STAGE COUNT. Tools are not named; the key is written to audit-key.json."""
import collections
import json
import random
import sys

from claude_cli import RUN

stage, count = sys.argv[1], int(sys.argv[2])
tasks = {t["id"]: t for t in map(json.loads, (RUN / "tasks.jsonl").read_text().splitlines())}
pools = collections.defaultdict(list)
for path in sorted((RUN / "runs" / stage).glob("*/*/grade.json")):
    run, grade = json.loads((path.parent / "result.json").read_text()), json.loads(path.read_text())
    if "shown" in grade and run["arm"] != "none":
        pools[run["arm"], grade["passed"]].append((run, grade))
rng, drawn = random.Random(1222), []
for pool in pools.values():
    rng.shuffle(pool)
while len(drawn) < count and any(pools.values()):
    for key in sorted(pools):
        if pools[key] and len(drawn) < count:
            drawn.append(pools[key].pop())
rng.shuffle(drawn)
(RUN / "audit-key.json").write_text(json.dumps([dict(arm=r["arm"], task=r["task"], passed=g["passed"]) for r, g in drawn], indent=1))
for i, (run, grade) in enumerate(drawn, 1):
    task = tasks[run["task"]]
    print(f"\n#{i} [{task['source']} {task['kind']}] {task['question'][:600]}")
    if task["grade"] == "fama":
        for n, c in enumerate(task["checks"], 1):
            print(f"   {n}. {c['q']} want {c['expected']} judge {grade['answers'].get(str(n), grade['answers'].get(n))}")
        print("   score", round(grade["score"], 2))
    else:
        print("   REF:", task["answer"][:700], "\n   JUDGE:", grade["reason"][:300])
    print("   REPLY:", grade["shown"][:1500].replace("\n", " "), "\n   PASSED:", grade["passed"])
