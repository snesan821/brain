"""Offline evidence retrieval on the original BEAM conversations with source IDs."""
import ast
from collections import Counter
from contextlib import closing
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
from urllib.request import urlretrieve

HERE = Path(__file__).resolve().parent
WORK = HERE / "build/target/beam"
sys.path.insert(0, str(HERE.parent))
import memory as bench

PIN = "3205395e897e7318c7b094ef4e6047b9b82dbb03"
HASHES = {
    "100K": "c0519be25907005ba873c927c50877471d550873039d96c041554d0075a78ace",
    "500K": "af05921c979355038e1761b7cde3d2dd713200dd3071b278de0200f6c7f30122",
    "1M": "41b5acbbb55a586b1305514ef9d9fb03365d9b3331b598a1c2dd7603d93ef533",
}


def ids(value):
    if isinstance(value, int):
        yield value
    elif isinstance(value, (list, dict)):
        for part in value.values() if isinstance(value, dict) else value:
            yield from ids(part)
    else:
        raise ValueError("unexpected source ID")


def conversation(chat, probes):
    counts = Counter(t["id"] for group in chat for t in group)
    documents = []
    for session, group in enumerate(chat):
        stamp = datetime.strptime(group[0]["time_anchor"], "%B-%d-%Y").date()
        for turn in group:
            name = str(turn["id"]) if counts[turn["id"]] == 1 else f"duplicate-{len(documents)}"
            text = re.sub(r"\s*->->\s*\d+,\d+\s*$", "", turn["content"])
            documents.append(bench.Document(name, str(session), stamp, (turn["role"] + ": " + text,)))
    for label, questions in probes.items():
        for q in questions:
            sources = set(ids(q.get("source_chat_ids", [])))
            reason = "" if sources else "no_ids"
            if any(counts[i] != 1 for i in sources):
                reason = "ambiguous_ids"
            yield documents, bench.Question(q["question"], label, frozenset(map(str, sources))), reason


def evaluate(chat, probes):
    """Referenced messages among the first 5 and 25 that recall returns for each question."""
    cases = list(conversation(chat, probes))
    with closing(sqlite3.connect(":memory:")) as db:
        owners = bench.index_sessions(db, cases[0][0])
        bench.hybrid.embed(db, install=True)
        for _, question, reason in cases:
            row = dict(question=bench.digest([question.text, sorted(question.gold)]))
            if not reason:
                found = bench.unique_sources(bench.recalled(db, question), owners, "evidence")
                row["recall"] = [len(question.gold.intersection(found[:k])) for k in (5, 25)]
            yield row


def collect():
    """Add recall's counts to the committed rows, which hold the BM25 and turn-anchored runs of older-runs.patch."""
    found = []
    for split, histories in (("100K", 20), ("500K", 35)):
        for i in range(histories):
            path = WORK / f"recall-{split}-{i}.jsonl"
            new = list(map(json.loads, path.read_bytes().splitlines())) if path.exists() else []
            if len(new) != 20:
                raise ValueError(f"incomplete BEAM history {split}/{i}")
            found.extend(new)
    rows = list(map(json.loads, (HERE / "beam.jsonl").read_bytes().splitlines()))
    if [row["question"] for row in rows] != [row["question"] for row in found]:
        raise ValueError("BEAM questions differ from the committed rows")
    (HERE / "beam.jsonl").write_text("".join(json.dumps(row | new) + "\n" for row, new in zip(rows, found)))


def histories(split):
    """The chat and the probes of each history in one release file, fetched once and checked."""
    import duckdb
    path = WORK / (split + ".parquet")
    if not path.exists():
        urlretrieve(f"https://huggingface.co/datasets/Mohammadta/BEAM/resolve/{PIN}/data/"
                    f"{split}-00000-of-00001.parquet", path)
    if hashlib.sha256(path.read_bytes()).hexdigest() != HASHES[split]:
        raise ValueError("BEAM checksum mismatch")
    query = "SELECT chat, probing_questions FROM read_parquet(?) ORDER BY conversation_id"
    return [(chat, ast.literal_eval(probes)) for chat, probes in duckdb.connect().execute(query, [str(path)]).fetchall()]


def main():
    for split in ("100K", "500K"):
        for i, (chat, probes) in enumerate(histories(split)):
            output = WORK / f"recall-{split}-{i}.jsonl"
            if not output.exists():
                results = list(evaluate(chat, probes))
                output.write_text("".join(json.dumps(row) + "\n" for row in results))
            print(split, i + 1, flush=True)
    collect()


if __name__ == "__main__":
    if sys.argv[1:] == ["--collect"]:
        collect()
    else:
        main()
