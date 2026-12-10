"""Measure brain retrieval against public session and turn evidence IDs."""

import argparse
import hashlib
import importlib.metadata
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import textwrap
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime
from math import log2
from pathlib import Path
from tempfile import NamedTemporaryFile
from types import SimpleNamespace
from urllib.request import urlopen

from brain_cli import hybrid, memory, search, store
from brain_cli.settings import DEFAULT_PARSE, model_cache_dir
from memory_splits import DATASETS, checked_split, digest, log_tests

ROOT = Path(__file__).resolve().parents[1]
CUTOFFS = (1, 5, 10, 25)
DEPTH = max(CUTOFFS)
POOL = max(64, DEPTH * 3)
MODEL_SNAPSHOTS = {
    "encoder": ("Qdrant/bge-small-en-v1.5-onnx-Q", "aa8f8b060edb00e03bfdd08813a2949946c8ba55",
                "model_optimized.onnx"),
    "reranker": ("Xenova/ms-marco-MiniLM-L-6-v2", "a09144355adeed5f58c8ed011d209bf8ee5a1fec",
                 "onnx/model.onnx"),
}
WRAP = textwrap.TextWrapper(width=1200, break_on_hyphens=False)
CONFIGS = {
    "bm25": {"mode": "bm25"},
    "hybrid": {"mode": "hybrid"},
    "fusion": {"mode": "fusion", "dense_weight": 0.7},
    "rerank": {"mode": "fusion", "dense_weight": 0.7, "rerank": 0.5},
    "focus": {"mode": "fusion", "dense_weight": 0.8, "focus": True},
    "focus-rerank": {"mode": "fusion", "dense_weight": 0.8, "focus": True, "rerank": 0.5},
    "context-rerank": {"mode": "fusion", "dense_weight": 0.8, "focus": True, "rerank": 0.5,
                       "context": True},
}


@dataclass(frozen=True)
class Document:
    evidence: str
    session: str
    date: date
    turns: tuple[str, ...]


@dataclass(frozen=True)
class Question:
    text: str
    label: str
    gold: frozenset[str]
    as_of: date | None = None


def longmemeval_cases(rows):
    for row in rows:
        if row["question_id"].endswith("_abs"):
            yield [], []
            continue
        documents = [
            Document(key, key, lme_date(stamp), tuple(
                f"{turn['role']}: {turn['content']}" for turn in turns
            ))
            for key, stamp, turns in zip(
                row["haystack_session_ids"], row["haystack_dates"], row["haystack_sessions"], strict=True
            )
        ]
        yield documents, [
            Question(row["question"], row["question_type"], frozenset(row["answer_session_ids"]),
                     lme_date(row["question_date"]))
        ]


def lme_date(stamp):
    return date.fromisoformat(stamp.split()[0].replace("/", "-"))


def locomo_cases(rows):
    for row in rows:
        conversation = row["conversation"]
        documents = []
        for key, turns in conversation.items():
            if not re.fullmatch(r"session_\d+", key):
                continue
            stamp = datetime.strptime(conversation[f"{key}_date_time"], "%I:%M %p on %d %B, %Y").date()
            for turn in turns:
                text = f"{turn['speaker']}: {turn['text']}"
                if caption := turn.get("blip_caption"):
                    text += f" [Image: {caption}]"
                evidence = turn["dia_id"]
                documents.append(Document(evidence, evidence.partition(":")[0], stamp, (text,)))
        yield documents, [
            Question(row["question"], str(row["category"]), frozenset(row["evidence"]))
            for row in row["qa"] if row["category"] != 5 and row.get("evidence")
        ]


def note_name(index):
    # Letters avoid matching the dates and counts in the questions.
    return "note" + "".join(chr(97 + index // 26**power % 26) for power in (2, 1, 0)) + ".md"


def index_documents(db, documents):
    db.row_factory = sqlite3.Row
    for statement in store.SCHEMA:
        db.execute(statement)
    mapping = {}
    attributes = SimpleNamespace(st_mtime_ns=0, st_ctime_ns=0, st_size=0)
    for index, document in enumerate(documents):
        file = note_name(index)
        lines = [
            line for turn in document.turns for part in WRAP.wrap(" ".join(turn.split()))
            for line in (part, "")
        ]
        store.add_note(db, file, file, attributes, lines, DEFAULT_PARSE, source_date=document.date.isoformat())
        mapping[file] = document
    return mapping


class EncoderCache:
    """Reuse corpus vectors, with similarly sized passages in a CPU batch."""

    def __init__(self, encoder):
        self.encoder = encoder
        self.passages = {}
        self.query_embed = encoder.query_embed

    def passage_embed(self, texts):
        missing = sorted(set(texts).difference(self.passages), key=lambda text: (len(text), text))
        if missing:
            self.passages.update(zip(
                missing, self.encoder.passage_embed(missing, batch_size=16), strict=True
            ))
        return (self.passages[text] for text in texts)


def ranks(db, configs, question, backend, reranker, dates, contexts):
    modes = {config["mode"] for config in configs.values()}
    lexical = search.lexical(db, question.text, POOL) if modes & {"bm25", "hybrid"} else []
    dense = hybrid.semantic(db, question.text, memory.CANDIDATES if "fusion" in modes else POOL,
                            backend=backend) if modes != {"bm25"} else []
    rewritten = {}
    groups = {}
    for name, config in configs.items():
        mode = config["mode"]
        if mode == "bm25":
            yield name, lexical
        elif mode == "hybrid":
            yield name, search.fuse(lexical, dense[:POOL], POOL)
        else:
            focused = config.get("focus", False)
            if focused not in rewritten:
                query = memory.focus_query(question.text, backend) if focused else memory.rewrite(question.text)
                rewritten[focused] = search.lexical(db, query, memory.CANDIDATES)
            weight = config["dense_weight"]
            key = (focused, weight)
            if key not in groups:
                groups[key] = memory.merge(rewritten[focused], dense, question.text, as_of=question.as_of,
                                           dates=dates, dense_weight=weight)
            if "rerank" in config:
                yield name, memory.rerank(groups[key], question.text, reranker, weight=config["rerank"],
                                          contexts=contexts if config.get("context") else None)
            else:
                yield name, [group[0] for group in groups[key]]


def unique_sources(hits, mapping, unit):
    return list(dict.fromkeys(getattr(mapping[hit["file"]], unit) for hit in hits))[:DEPTH]


def measures(ranking, gold):
    values = {}
    for k in CUTOFFS:
        top = ranking[:k]
        gains = [1 / log2(rank + 2) for rank, source in enumerate(top) if source in gold]
        ideal = sum(1 / log2(rank + 2) for rank in range(min(k, len(gold))))
        values.update({
            f"any@{k}": float(bool(gains)),
            f"all@{k}": float(len(gains) == len(gold)),
            f"recall@{k}": len(gains) / len(gold),
            f"ndcg@{k}": sum(gains) / ideal,
        })
    return values


class Score:
    def __init__(self):
        self.groups = defaultdict(list)
        self.incomplete_gold = 0

    def add(self, question, docs, hits):
        source_sessions = {item.evidence: item.session for item in docs.values()}
        self.incomplete_gold += int(not question.gold.issubset(source_sessions))
        evidence = unique_sources(hits, docs, "evidence")
        sessions = unique_sources(hits, docs, "session")
        session_gold = {source_sessions.get(key, key.partition(":")[0]) for key in question.gold}
        scored = {
            "evidence": measures(evidence, question.gold),
            "session": measures(sessions, session_gold),
        }
        self.groups["overall"].append(scored)
        self.groups[question.label].append(scored)

    def result(self):
        groups = {}
        for label, group in self.groups.items():
            groups[label] = {"queries": len(group)}
            for unit in ("evidence", "session"):
                groups[label][unit] = {
                    metric: round(sum(row[unit][metric] for row in group) / len(group), 8)
                    for metric in group[0][unit]
                }
        return {"incomplete_gold": self.incomplete_gold, "groups": groups}


def fetch_data(name, directory):
    url, expected = DATASETS[name]
    path = directory / f"{name}.json"
    if path.exists():
        return
    directory.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=directory, delete=False) as output:
        temporary = Path(output.name)
    try:
        with urlopen(url, timeout=90) as source, temporary.open("wb") as target:
            shutil.copyfileobj(source, target, length=2**20)
        with temporary.open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() != expected:
                raise ValueError(f"{name} download checksum differs from the pinned release")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def model_snapshot(kind):
    from huggingface_hub import snapshot_download

    repo, revision, model_file = MODEL_SNAPSHOTS[kind]
    return snapshot_download(
        repo, revision=revision, cache_dir=model_cache_dir(), token=False,
        allow_patterns=["*.json", "vocab.txt", model_file],
        ignore_patterns=["onnx/*.json", "*.onnx.json"],
    )


def load_models(configs):
    backend = None
    if any(config["mode"] != "bm25" for config in configs.values()):
        numpy, encoder = hybrid.load_encoder(model_path=model_snapshot("encoder"))
        backend = numpy, EncoderCache(encoder)
    reranker = None
    if any("rerank" in config for config in configs.values()):
        reranker = memory.load_reranker(model_path=model_snapshot("reranker"))
    return backend, reranker


def adjacent_turns(mapping):
    ordered = list(mapping.items())
    turns = list(mapping.values())
    return {
        file: " ".join(turns[index + step].turns[0] for step in (-1, 1)
                       if 0 <= index + step < len(ordered) and turns[index + step].session == item.session)
        for index, (file, item) in enumerate(ordered)
    }


def evaluate(name, rows, configs, backend, reranker):
    cases = longmemeval_cases(rows) if name == "longmemeval-s" else locomo_cases(rows)
    scores = {config: Score() for config in configs}
    total = len(rows) if name == "longmemeval-s" else sum(len(row["qa"]) for row in rows)
    scored = 0
    for count, (documents, questions) in enumerate(cases, 1):
        if count % 20 == 0:
            print(f"{name}: processed {count - 1} of {len(rows)} histories", file=sys.stderr)
        if not questions:
            continue
        scored += len(questions)
        with closing(sqlite3.connect(":memory:")) as db:
            mapping = index_documents(db, documents)
            if backend is not None:
                hybrid.embed(db, backend=backend)
            dates = {file: item.date for file, item in mapping.items()}
            contexts = adjacent_turns(mapping) if name == "locomo" and any(
                config.get("context") for config in configs.values()
            ) else None
            for question in questions:
                for config, hits in ranks(db, configs, question, backend, reranker, dates, contexts):
                    scores[config].add(question, mapping, hits)
    results = {key: score.result() for key, score in scores.items()}
    for result in results.values():
        result["excluded_questions"] = total - scored
    return results


def implementation():
    files = sorted((ROOT / "src" / "brain_cli").glob("*.py"))
    files.extend(ROOT / "bench" / name for name in (
        "memory.py", "memory_splits.py", "memory-splits.json", "quora_splits.py"
    ))
    return digest({str(file.relative_to(ROOT)): hashlib.sha256(file.read_bytes()).hexdigest() for file in files})


def run(name, args):
    configs = {key: CONFIGS[key] for key in dict.fromkeys(args.config or CONFIGS)}
    if args.fetch:
        fetch_data(name, args.directory)
    rows = checked_split(name, args.directory, args.split)
    ledger = args.directory / "test-runs.jsonl"
    specs = {
        key: {
            "benchmark": name, "dataset_sha256": DATASETS[name][1], "configuration": config,
            "implementation": implementation(),
        }
        for key, config in configs.items()
    }
    backend, reranker = load_models(configs)
    if args.split == "dev":
        return evaluate(name, rows, configs, backend, reranker)

    status = subprocess.check_output(
        ["git", "status", "--porcelain", "--", "bench", "src/brain_cli"], cwd=ROOT, text=True
    )
    if status:
        raise ValueError("commit the benchmark and search code before held-out evaluation")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    versions = {"python": sys.version.split()[0], "sqlite": sqlite3.sqlite_version}
    if backend:
        for package in ("fastembed", "numpy", "onnxruntime", "huggingface-hub"):
            versions[package] = importlib.metadata.version(package)
    log_tests(ledger, [(spec, {"config": key, "revision": revision, "versions": versions})
                       for key, spec in specs.items()], "started")
    try:
        results = evaluate(name, rows, configs, backend, reranker)
    except BaseException as error:
        log_tests(ledger, [(spec, {"config": key, "error": type(error).__name__})
                           for key, spec in specs.items()], "failed")
        raise
    log_tests(ledger, [(spec, {"config": key, "result": results[key]})
                       for key, spec in specs.items()], "completed")
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="directory with the pinned benchmark files")
    parser.add_argument("--benchmark", action="append", choices=DATASETS)
    parser.add_argument("--fetch", action="store_true", help="download missing public inputs")
    parser.add_argument("--split", default="dev", choices=("dev", "test"))
    parser.add_argument("--config", action="append", choices=CONFIGS)
    args = parser.parse_args()
    output = {name: run(name, args) for name in dict.fromkeys(args.benchmark or DATASETS)}
    print(json.dumps(output, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
