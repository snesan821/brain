"""Capture the actual top five and measure the registered LongMemEval-S variant."""
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from time import perf_counter

import tiktoken

from gbrain_client import HERE, WORK, engine

sys.path.insert(0, str(HERE.parent))
import memory as bench

DATA = WORK / "memory"
PROFILE = "session-wide-75"


class Capture(bench.Score):
    def add(self, question, docs, hits, seconds):
        positions = {name:i for i, name in enumerate(docs)}
        self.result_ids = [positions[h["file"]] for h in hits]
        self.elapsed = seconds


def measure(documents, q, backend, paths, gb):
    capture = Capture()
    bench.rust_scores(paths, documents, [q], {PROFILE: bench.CONFIGS[PROFILE]},
                      {PROFILE: capture}, backend)
    yield "brain", capture.result_ids, capture.elapsed
    texts = ["\n".join(d.turns) for d in documents]
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE VIRTUAL TABLE logs USING fts5(body, tokenize='porter unicode61')")
        db.executemany("INSERT INTO logs VALUES (?)", [(t,) for t in texts])
        start = perf_counter()
        rows = db.execute("SELECT rowid FROM logs WHERE logs MATCH ? ORDER BY bm25(logs),rowid LIMIT 5",
                          (bench.search.match_expression(q.text),)).fetchall()
        yield "sqlite", [r[0]-1 for r in rows], perf_counter()-start
    if gb(documents=texts)["count"] != len(texts):
        raise RuntimeError("gbrain import incomplete")
    start = perf_counter()
    ids = gb(query=q.text, limit=5)["ids"]
    yield "gbrain", [i-1 for i in ids], perf_counter()-start


def main():
    rows = bench.checked_split("longmemeval-s", DATA, "test")
    paths = bench.assets({PROFILE: bench.CONFIGS[PROFILE]})
    paths.update(binary=str(HERE.parents[1]/"rust/target/debug/brain"), scratch=str(WORK / "target"))
    backend = bench.memory.load_reranker(model_path=paths["reranker"])
    encoding = tiktoken.get_encoding("o200k_base")
    out = WORK / "retrieval.jsonl"
    seen = {json.loads(line)["question"] for line in out.read_text().splitlines()} if out.exists() else set()
    with engine() as gb, out.open("a") as file:
        for documents, questions in bench.longmemeval_cases(rows):
            for q in questions:
                key = bench.digest([q.text, sorted(q.gold)])
                if key in seen:
                    continue
                results = {}
                for name, ranking, elapsed in measure(documents, q, backend, paths, gb):
                    if any(i < 0 or i >= len(documents) for i in ranking):
                        raise ValueError("unexpected session id")
                    docs = [documents[i] for i in dict.fromkeys(ranking)][:5]
                    payload = [[d.session, d.date.isoformat(), d.turns] for d in docs]
                    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                    results[name] = dict(ids=[d.session for d in docs], seconds=elapsed,
                                         tokens=len(encoding.encode_ordinary(text)),
                                         passed=q.gold.issubset({d.session for d in docs}))
                print(json.dumps(dict(question=key, **results)), file=file, flush=True)


if __name__ == "__main__":
    main()
