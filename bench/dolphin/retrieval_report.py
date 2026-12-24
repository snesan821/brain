"""Recompute effective complete retrievals from anonymous per-question records."""
import csv
import json
from random import Random
import sys
from statistics import median

from report import HERE, effective, percentile, read_csv


def paired_interval(rows, arm):
    """Post-hoc sensitivity to the sampled questions with the measured timings fixed."""
    rng = Random(1221)
    # Each question contributes one task plus its resource charges.
    def parts(r):
        return r["passed"], 1 + r["seconds"]/30 + r["tokens"]/10000

    pairs = [(*parts(row["brain"]), *parts(row[arm])) for row in rows]
    differences = []
    for _ in range(10000):
        sample = rng.choices(pairs, k=len(pairs))
        a, b, c, d = map(sum, zip(*sample))
        differences.append(100 * (a/b - c/d))
    return dict(brain_minus_arm_low=percentile(differences, .025),
                brain_minus_arm_high=percentile(differences, .975))


def main():
    source = HERE / "retrieval.jsonl"
    data = (HERE/"build"/source.name if "--collect" in sys.argv else source).read_bytes()
    rows = list(map(json.loads, data.splitlines()))
    original = {r["question"]: bool(float(r["all@5"])) for r in read_csv("recall.csv")
                if r["profile"] == "longmemeval-s-session-wide-75"}
    if len(original) != 367 or len(rows) != 367 or {r["question"] for r in rows} != original.keys():
        raise ValueError("incomplete or duplicate questions")
    if any(r["brain"]["passed"] != original[r["question"]] for r in rows):
        raise ValueError("Brain outcomes differ from the separate recall run")
    results = []
    for arm in ["brain", "sqlite", "gbrain"]:
        hits = [r[arm] for r in rows]
        passed = sum(h["passed"] for h in hits)
        times = [h["seconds"] for h in hits]
        tokens = sum(h["tokens"] for h in hits)
        results.append(dict(arm=arm, effective=effective(passed, len(rows), sum(times), tokens),
                            passed=passed, questions=len(rows), seconds=sum(times), tokens=tokens,
                            full_fives=sum(len(h["ids"]) == 5 for h in hits),
                            pct=100*passed/len(rows), tokens_question=tokens/len(rows),
                            p50_ms=1000*median(times), p95_ms=1000*percentile(times, .95),
                            **(paired_interval(rows, arm) if arm != "brain" else {})))
    if "--collect" in sys.argv:
        source.write_bytes(data)
    with (HERE/"retrieval.csv").open("w") as file:
        writer = csv.DictWriter(file, results[-1], lineterminator="\n")
        writer.writeheader()
        writer.writerows(results)


if __name__ == "__main__":
    main()
