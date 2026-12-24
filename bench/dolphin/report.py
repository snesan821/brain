"""Recompute chart rows from anonymous numeric receipts without model access."""
import csv
import json
import sys
from pathlib import Path
from statistics import mean, median

HERE = Path(__file__).resolve().parent
PEOPLE = ["riley", "morgan", "alex"]


def effective(passed, n, seconds, tokens):
    return 100 * passed / (n + seconds/30 + tokens/10000)


def percentile(values, q):
    if not values:
        return None
    values = sorted(values)
    pos = q * (len(values) - 1)
    low = int(pos)
    return values[low] + (pos - low) * (values[min(low + 1, len(values) - 1)] - values[low])


def summary(rows):
    n = len(rows)
    passed = sum(r["passed"] for r in rows)
    durations = [r["seconds"] for r in rows]
    ms = [v for r in rows for v in r["search_ms"]]
    inputs, cached, written, outputs = [sum(r["usage"][k] for r in rows) for k in
        ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens")]
    tokens = inputs + outputs
    cost = ((inputs - cached - written) * .20 + written * .25 + cached * .02 + outputs * 1.20) / 1e6
    missing = sum("interruption" in r and r["interruption"]["usage"] is None for r in rows)
    return dict(effective=effective(passed, n, sum(durations), tokens),
                passed=passed, tasks=n, seconds=sum(durations), tokens=tokens, pct=passed*100/n,
                attempts_missing_usage=missing,
                usd=cost, passed_per_usd=passed/cost if cost else None, ingest_usd=0, ingest_tokens=0,
                input_tokens=inputs, cached_tokens=cached, written_tokens=written, output_tokens=outputs,
                tokens_task=tokens/n, p50_s=percentile(durations, .5),
                searches=len(ms), search_p50_ms=percentile(ms, .5), search_p95_ms=percentile(ms, .95))


def chart(rows):
    for stage, arm in sorted(set((r["stage"], r["arm"]) for r in rows)):
        subset = [r for r in rows if (r["stage"], r["arm"]) == (stage, arm)]
        pairs = {(r["persona"], r["task"]) for r in subset}
        if len(pairs) != len(subset):
            raise ValueError("duplicate task")
        if any(p not in PEOPLE or not 1 <= int(i) <= 200 or i != f"{int(i):03d}" for p, i in pairs):
            raise ValueError("invalid task")
        groups = {"riley": ["riley"]} if stage == "pilot" else {
            **{p: [p] for p in PEOPLE}, "held": PEOPLE[1:], "all": PEOPLE}
        for name, people in groups.items():
            selected = [r for r in subset if r["persona"] in people]
            target = 40 if stage == "pilot" else 200 * len(people)
            if selected and (name != "all" or len({r["persona"] for r in selected}) == 3):
                yield dict(stage=stage, arm=arm, split=name, target=target,
                           status="complete" if len(selected) == target else "partial",
                           grading="graded locally", **summary(selected))


def read_csv(name):
    with (HERE / name).open() as file:
        return list(csv.DictReader(file))


def beam_recall(path):
    rows = list(map(json.loads, path.read_text().splitlines()))
    for size, target in (("100K", 400), ("500K", 700), ("100K+500K", 1100)):
        split = [r for r in rows if r["split"] in size.split("+")]
        if len(split) != target:
            raise ValueError("incomplete BEAM results")
        scored = [r for r in split if not r["excluded"]]
        for arm in ("recall", "turn-anchored", "bm25"):
            if arm not in scored[0]:
                continue
            metrics = {f"recall@{k}": mean(r[arm][i]/r["gold"] for r in scored)
                       for i, k in enumerate((5, 25))}
            yield dict(stage="beam", arm=arm, split=size, target=target, questions=len(scored),
                       no_ids=sum(r["excluded"] == "no_ids" for r in split),
                       ambiguous_ids=sum(r["excluded"] == "ambiguous_ids" for r in split), **metrics)


def comparisons():
    for r in read_csv("published.csv"):
        yield dict(stage="published", arm=r.pop("system"), split="all", **r)
    if (HERE / "retrieval.csv").exists():
        for r in read_csv("retrieval.csv"):
            yield dict(stage="retrieval", split="LongMemEval-S", search_p50_ms=r.pop("p50_ms"),
                       search_p95_ms=r.pop("p95_ms"), **r)
    recall = read_csv("recall.csv")
    for profile in sorted({r["profile"] for r in recall}):
        samples = [r for r in recall if r["profile"] == profile]
        metrics = {key: mean(float(r[key]) for r in samples)
                   for key in ("any@5", "all@5", "recall@5", "recall@25")}
        yield dict(stage="recall", arm="brain", split=profile, questions=len(samples), **metrics)
    if (HERE / "beam.jsonl").exists():
        yield from beam_recall(HERE / "beam.jsonl")
    speed = [r for r in read_csv("speed.csv") if r["control_in_band"] == "True"]
    for engine in sorted({r["engine"] for r in speed}):
        samples = [r for r in speed if r["engine"] == engine]
        metrics = {key: median(float(r[key]) for r in samples)
                   for key in ("p50_ms", "p95_ms", "p99_ms", "qps16", "ndcg10", "index_bytes")}
        yield dict(stage="speed", arm=engine, split="BEIR Quora", **metrics)


def main():
    file = HERE / "tasks.jsonl"
    collect = "--collect" in sys.argv
    if collect:
        tasks = [dict(stage=stage, **json.loads(path.read_bytes()))
                 for stage in ("pilot", "final")
                 for path in sorted((HERE / "build" / stage).glob("**/result.json"))]
        if not tasks:
            raise ValueError("no local task results")
    else:
        tasks = list(map(json.loads, file.read_bytes().splitlines()))
    rows = list(chart(tasks))
    if collect:
        file.write_text("".join(json.dumps(row, separators=(",", ":"))+"\n" for row in tasks))
    (HERE / "results.json").write_text(json.dumps(rows, indent=2)+"\n")
    rows.extend(comparisons())
    columns = dict.fromkeys(key for row in rows for key in row)
    with (HERE / "chart.csv").open("w") as f:
        writer = csv.DictWriter(f, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
