"""Recompute published scores from the publishers' numeric task fields."""
import csv
import hashlib
import json
import tarfile
import zipfile
from pathlib import Path
from urllib.request import urlretrieve

from report import HERE, PEOPLE, effective, percentile

ROOT = HERE / "build"
ARCHIVES = {
    "graphon.zip": "https://github.com/sphillips-graphon/dolphinbench/releases/download/graphon-v1-20261103/graphon-v1-submission.zip",
    "hatch.tgz": "https://huggingface.co/datasets/clavia-labs/agent-memory-benchmarks/resolve/560efcf30a39b87dbbcbe9a32c0e45468984f6f7/dolphinbench.tar.gz",
}
SHA256 = {
    "graphon.zip": "aefe6a52b29b6c03f3015cfc1caa848a40445fcc9f1e0b873a71497f80e61581",
    "hatch.tgz": "7c58c0810ea70b55fb6d7992cf088d153be0f97f567afde90be6a368e97aa7f8",
}


def records():
    with zipfile.ZipFile(ROOT / "graphon.zip") as z:
        history = json.loads(z.read("ingestion.json"))
        graph = json.loads(z.read("tests.json"))
    assert len(history["sessions"]) == 13539
    assert all(not tokens(row) for row in history["sessions"])
    yield "Graphon V1", "Graphon", history["total_cost_usd"] + graph["total_cost_usd"], [
        (r["persona"], r["test_id"], all(g["passed"] for g in r["grading"]),
         r["duration_ms"]/1000, tokens(r)) for r in graph["tests"]]
    grades, audit = {}, {}
    with tarfile.open(ROOT / "hatch.tgz") as archive:
        for item in archive:
            _, run, group, *file = item.name.split("/")
            if run != "dolphinbench_log_gpt-5.6-luna_high_20261124":
                continue
            data = json.load(archive.extractfile(item))
            if group == "summary.json":
                summary = data
            if group in ("audit", "grades"):
                key = Path(file[0]).stem
                if group == "grades":
                    grades[key] = data["passed"]
                else:
                    audit[key] = data["duration_ms"]/1000, data["totals"]["input"] + data["totals"]["output"]
    assert grades.keys() == audit.keys()
    assert sum(v[1] for v in audit.values()) == sum(summary["tokens"][k] for k in ("input","output"))
    yield "Raw log", "Tardigrade", summary["total_cost_usd"], [
        (*k.split("_"), grades[k], *audit[k]) for k in sorted(audit)]


def tokens(row):
    return sum(m["usage"]["input_tokens"] + m["usage"]["output_tokens"]
               for m in row["messages"] if m["role"] == "assistant")


def main():
    ROOT.mkdir(exist_ok=True)
    for name, url in ARCHIVES.items():
        if not (ROOT / name).exists():
            urlretrieve(url, ROOT / name)
        if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != SHA256[name]:
            raise ValueError(f"published archive changed: {name}")
    with (HERE / "published.csv").open() as handle:
        rows = list(csv.DictReader(handle))
    for row in rows:
        row.update(effective="", passed_per_usd=int(row["passed"])/float(row["usd"]), seconds="", tokens="")
    with (HERE / "published-tasks.csv").open("w") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["system", "persona", "task", "passed", "seconds", "tokens"])
        for name, harness, cost, runs in records():
            assert {(p, int(i)) for p, i, *_ in runs} == {(p,i) for p in PEOPLE for i in range(1,201)}
            writer.writerows((name, *r) for r in runs)
            row = next(r for r in rows if r["harness"] == harness)
            passed = sum(r[2] for r in runs)
            assert len(runs) == 600 and passed == int(row["passed"])
            seconds, volume = sum(r[3] for r in runs), sum(r[4] for r in runs)
            row.update(seconds=seconds, tokens=volume, usd=cost, passed_per_usd=passed/cost,
                       p50_s=percentile([r[3] for r in runs], .5),
                       effective=effective(passed, len(runs), seconds, volume))
    columns = "system effective passed_per_usd passed tasks seconds tokens pct usd p50_s harness model source_date checked url"
    with (HERE / "published.csv").open("w") as file:
        writer = csv.DictWriter(file, columns.split(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
