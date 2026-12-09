"""Score the Rust rankers on the original brain-bench-1 histories and labels."""

import argparse
from collections import defaultdict
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from statistics import mean
import subprocess
import sys


def passages(database, sessions):
    uri = database.resolve().as_uri() + "?mode=ro&immutable=1"
    by_path = {f"history/{i:05d}-{session.date}.md": session.id
               for i, session in enumerate(sessions)}
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        rows = conn.execute(
            "SELECT c.id, d.path, c.text FROM chunks c JOIN docs d ON c.doc = d.id ORDER BY c.id"
        ).fetchall()
    return ([{"_id": key, "text": text} for key, _, text in rows],
            {key: by_path[path] for key, path, _ in rows})


def score(proc, root, histories, metric):
    scores = defaultdict(list)
    count = 0
    for i, corpus in enumerate(histories):
        count += 1
        queries = [query for query in corpus.questions if not query.excluded]
        if not queries:
            continue
        database = root / f"{i:04d}" / "brain" / "brain.db"
        rows, by_id = passages(database, corpus.sessions)
        proc.stdin.write(json.dumps({"passages": rows, "queries": [q.text for q in queries]}) + "\n")
        proc.stdin.flush()
        rankings = json.loads(proc.stdout.readline())
        for query, pair in zip(queries, rankings, strict=True):
            for key, ids in zip(("keyword", "hybrid"), pair, strict=True):
                ranked = list(dict.fromkeys(by_id[doc] for doc in ids))
                scores[key].append(metric(ranked, query.sessions))
    return {
        key: {"histories": count, "questions": len(rows),
              **{name: mean(row[name] for row in rows) for name in ("recall@5", "recall@10", "ndcg@10")}}
        for key, rows in scores.items()
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original", required=True, type=Path)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.original.resolve()))
    from bench import datasets, metrics, sources

    results = {}
    with subprocess.Popen([args.binary, "recall", args.model], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True, encoding="utf-8") as proc:
        for name, loader in [("LoCoMo", datasets.locomo), ("LongMemEval-S", datasets.longmemeval)]:
            filename, _, digest = sources.PINNED[name]
            path = sources.DATA / filename
            if not path.is_file():
                results[name] = {"skipped": f"Missing original {filename}"}
                continue
            if sources.checksum(path) != digest:
                raise ValueError(f"Dataset checksum mismatch: {filename}")
            results[name] = score(
                proc, sources.DATA / "core" / name.lower(), loader(path), metrics.retrieval
            )
            print(name, json.dumps(results[name]), flush=True)
        proc.stdin.close()
        if proc.wait() != 0:
            raise RuntimeError("Rust recall evaluation failed")
    args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
