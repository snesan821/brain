"""Re-aggregate published gbrain or archived local LongMemEval-S retrieval."""

import argparse
import gzip
import hashlib
import json
from pathlib import Path
from statistics import median
from urllib.request import urlopen

from memory_splits import checked_split

GITHUB = "https://raw.githubusercontent.com/garrytan/gbrain-evals/e06cc93e1beef0ca08c8b04fafd31718110eb0e2"
RECEIPT = "/docs/benchmarks/2026-10-04-longmemeval-opaque-followups/1a-harness/A2/rows.ndjson.gz"
SHA256 = "2514180fa6b992ae4807d9072de4e71def2cbe48207fcba7b8333a96e0726e09"
LOCAL_CONTROLS = ("brain", "bm25", "dense", "mempalace", "txtai")


def summarize(rows, test):
    published = {}
    for row in rows:
        if "question_id" not in row or row["abstention"]:
            continue
        key = row["question_id"]
        if key in published:
            raise ValueError("duplicate question in the gbrain receipt")
        published[key] = row
    if (len(published), sum(row["recall_any_hit"] for row in published.values()),
            sum(row["recall_all_hit"] for row in published.values())) != (470, 470, 451):
        raise ValueError("source receipt differs from the published gbrain report")
    pairs = [(row, published[row["question_id"]]) for row in test if not row["question_id"].endswith("_abs")]
    if any(len(set(row["answer_session_ids"])) != receipt["gold_total"] for row, receipt in pairs):
        raise ValueError("gold set sizes disagree with the gbrain receipt")
    size = len(pairs)
    return {
        "benchmark": "longmemeval-s",
        "system": "gbrain A2, opaque ids",
        "queries": size,
        "any@5": sum(receipt["recall_any_hit"] for _, receipt in pairs) / size,
        "all@5": sum(receipt["recall_all_hit"] for _, receipt in pairs) / size,
        "recall@5": sum(receipt["gold_found"] / receipt["gold_total"] for _, receipt in pairs) / size,
        "receipt_sha256": SHA256,
    }


def summarize_local(directory, test):
    from memory import measures

    gold = {row["question_id"]: set(row["answer_session_ids"])
            for row in test if not row["question_id"].endswith("_abs")}
    report = {}
    for system in LOCAL_CONTROLS:
        base = directory / f"longmemeval-s--{system}"
        rows = json.loads(base.with_suffix(".queries.json").read_text(encoding="utf-8"))
        by_id = {row["id"]: row for row in rows}
        if len(by_id) != len(rows):
            raise ValueError(f"duplicate question in the {system} local receipt")
        matched = [by_id[key] for key in gold]
        if any(set(row["gold"]) != gold[row["id"]] for row in matched):
            raise ValueError(f"gold session IDs disagree with the {system} local receipt")
        values = [measures(list(dict.fromkeys(row["ranked"])), gold[row["id"]]) for row in matched]
        latency = sorted(row["latency_ms"] for row in matched)
        archived = json.loads(base.with_suffix(".json").read_text(encoding="utf-8"))
        report[system] = {
            "queries": len(matched),
            **{key: sum(row[key] for row in values) / len(values) for key in values[0]},
            "query_median_ms": median(latency),
            "query_p95_ms": latency[round(0.95 * (len(latency) - 1))],
            "archive_index_bytes": archived["index_bytes"],
            "archive_index_seconds": archived["index_seconds"],
            "archive_corpora": archived["corpora"],
        }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="directory with the pinned LongMemEval-S dataset")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--receipt", type=Path, help="read the pinned gbrain receipt from a local file")
    source.add_argument("--local-results", type=Path, help="directory with the archived local control results")
    args = parser.parse_args()
    test = checked_split("longmemeval-s", args.directory, "test")
    if args.local_results:
        print(json.dumps(summarize_local(args.local_results, test), indent=2, sort_keys=True))
        return
    if args.receipt:
        raw = args.receipt.read_bytes()
    else:
        with urlopen(GITHUB + RECEIPT, timeout=90) as response:
            raw = response.read()
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError("gbrain receipt checksum differs from the pinned release")
    rows = (json.loads(line) for line in gzip.decompress(raw).split(b"\n") if line.strip())
    print(json.dumps(summarize(rows, test), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
