"""Prepare Quora inputs and evaluate the embedded Rust search engine."""

import argparse
from contextlib import closing
import csv
import fcntl
import json
import math
import os
from pathlib import Path
import re
import resource
import sqlite3
from statistics import mean, median
import struct
import subprocess
import tempfile

from quora_splits import INPUTS, load_split


def run(binary, *args):
    return subprocess.run([binary, *map(str, args)], check=True, capture_output=True).stdout


def passage_ids(home, output):
    """Resolve the original snapshot's chunk IDs to canonical Quora document IDs."""
    uri = (home / "brain.db").resolve().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        rows = conn.execute("SELECT c.id, d.path FROM chunks c JOIN docs d ON d.id = c.doc")
        ids = {key: int(re.fullmatch(r"q(\d+)\.md", Path(path).name)[1]) for key, path in rows}
    with (home / "brain-potion.vectors").open("rb") as snapshot:
        header = json.loads(snapshot.read(1024))
        ordered = [ids[key] for (key,) in struct.iter_unpack("<q", snapshot.read(header["count"] * 8))]
    if len(ordered) != 522_931 or len(set(ordered)) != len(ordered):
        raise ValueError("Expected exactly one original Potion vector per Quora passage")
    with output.open("wb") as stream:
        for key in ordered:
            stream.write(struct.pack("<Q", key))


def prepare(args):
    load_split(args.data, "calibration", verify_corpus=True)
    args.index.mkdir(parents=True, exist_ok=True)
    if not (args.index / "meta.json").is_file():
        run(args.binary, "keyword", args.data / "quora/corpus.jsonl", args.index)
    if args.home and not (args.index / "passages.usearch").is_file():
        with tempfile.TemporaryDirectory() as tmp:
            ids = Path(tmp) / "ids"
            passage_ids(args.home, ids)
            run(args.binary, "vectors", args.home / "brain-potion.vectors", ids, args.index,
                "--threads", args.threads)


def quality(results, queries):
    rows = []
    for ranking, query in zip(results, queries, strict=True):
        relevant = query["rel"]
        ranking = [doc for doc in ranking if str(doc) != query["id"]][:10]
        found = [(1 / math.log2(i + 2)) for i, doc in enumerate(ranking) if str(doc) in relevant]
        ideal = sum(1 / math.log2(i + 2) for i in range(min(len(relevant), 10)))
        rows.append({"id": query["id"], "ndcg10": sum(found) / ideal,
                     "recall10": len(found) / len(relevant)})
    return rows


def latency(samples):
    values = sorted(samples)
    return {f"p{p}": values[round((p / 100) * (len(values) - 1))] for p in (50, 95, 99)}


def evaluate(args):
    queries = load_split(args.data, args.split)
    kind = "hybrid" if args.model else "keyword"
    options = ["--limit", args.limit]
    if args.model:
        options += ["--model", args.model, "--candidates", args.candidates,
                    "--dense-weight", args.dense_weight, "--rank-weight", args.rank_weight,
                    "--expansion", args.expansion]
    else:
        options += ["--keyword-pool", args.keyword_pool, "--phrase-weight", args.phrase_weight]
    parameters = dict(limit=args.limit)
    if args.model:
        parameters.update(candidates=args.candidates, dense_weight=args.dense_weight,
                          rank_weight=args.rank_weight, expansion=args.expansion)
    else:
        parameters.update(candidates=args.keyword_pool, phrase_weight=args.phrase_weight)
    if args.split == "test":
        frozen = Path(__file__).with_name("quora-calibration-config.json")
        if parameters != json.loads(frozen.read_text(encoding="utf-8"))[kind]:
            raise ValueError(f"{kind} configuration differs from the frozen held-out settings")
        options += ["--timing"]
        if args.throughput:
            options += ["--throughput"]
    elif args.throughput:
        raise ValueError("Throughput reporting is available on the held-out split")

    args.output.parent.mkdir(exist_ok=True, parents=True)
    if args.output.exists() or (args.rows and args.rows.exists()):
        raise ValueError("Output exists. Each configuration has one held-out evaluation.")
    with tempfile.TemporaryDirectory() as tmp:
        query_file = Path(tmp) / "queries.json"
        query_file.write_text(json.dumps([query["text"] for query in queries]), encoding="utf-8")
        with open(Path(tempfile.gettempdir()) / "brain-retrieval-benchmark.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if args.split == "test" and os.getloadavg()[1] >= 8:
                raise ValueError("Five-minute load is at least 8")
            result = json.loads(run(args.binary, "search", args.index, query_file, *options))
    rows = quality(result["ranked"], queries)
    report = {metric: mean(row[metric] for row in rows) for metric in ("ndcg10", "recall10")}
    report["scored"] = len(rows)
    report.update(kind=kind, split=args.split, warm_load=result["warm_load"],
                  throughputs=result["throughput"], throughput_error=result["throughput_error"],
                  peak_rss_kib=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
                  input_sha256=INPUTS["q1000.json"])
    report["parameters"] = parameters
    report["runs"] = [{**{key: value for key, value in row.items() if key != "milliseconds"},
                       **latency(row["milliseconds"])} for row in result["runs"]]
    if report["runs"]:
        report["median"] = {key: median(row[key] for row in report["runs"])
                            for key in ("p50", "p95", "p99")}
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    if args.rows:
        timings = [f"run_{i + 1}_ms" for i in range(len(result["runs"]))]
        fields = ["id", "ndcg10", "recall10", *timings]
        with args.rows.open("x", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            for i, row in enumerate(rows):
                writer.writerow({**row, **{
                    column: sample["milliseconds"][i]
                    for column, sample in zip(timings, result["runs"], strict=True)
                }})
    print(json.dumps(report))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--index", required=True, type=Path)
    parser.add_argument("--binary", required=True, type=Path)
    subs = parser.add_subparsers(dest="command", required=True)
    build = subs.add_parser("prepare")
    build.add_argument("--home", type=Path, help="Source Brain index directory for vector import")
    build.add_argument("--threads", type=int, default=4)
    search = subs.add_parser("evaluate")
    search.add_argument("--split", choices=["calibration", "test"], required=True)
    search.add_argument("--output", type=Path, required=True)
    search.add_argument("--rows", type=Path)
    search.add_argument("--model", type=Path)
    search.add_argument("--limit", type=int, default=11)
    search.add_argument("--candidates", type=int, default=32)
    search.add_argument("--dense-weight", type=float, default=0.68)
    search.add_argument("--rank-weight", type=float, default=0.0)
    search.add_argument("--expansion", type=int, default=64)
    search.add_argument("--keyword-pool", type=int, default=24)
    search.add_argument("--phrase-weight", type=float, default=0.035)
    search.add_argument("--throughput", action="store_true")
    args = parser.parse_args()
    try:
        {"prepare": prepare, "evaluate": evaluate}[args.command](args)
    except subprocess.CalledProcessError as error:
        parser.exit(error.returncode, error.stderr.decode())


if __name__ == "__main__":
    main()
