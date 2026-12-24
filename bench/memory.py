"""Measure brain retrieval against public session and turn evidence IDs."""

import argparse
import hashlib
import importlib.metadata
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import textwrap
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime
from math import log2
from multiprocessing import get_context
from pathlib import Path
from statistics import median
from tempfile import NamedTemporaryFile, TemporaryDirectory
from time import perf_counter
from types import SimpleNamespace
from urllib.request import urlopen

from brain_cli import hybrid, memory, recall, search, store
from brain_cli.redact import redact_lines, redact_text
from brain_cli.settings import DEFAULT_PARSE, model_cache_dir
from memory_splits import DATASETS, checked_split, digest, log_tests

ROOT = Path(__file__).resolve().parents[1]
CUTOFFS = (1, 5, 10, 25)
DEPTH = max(CUTOFFS)
LONGMEMEVAL_WORKERS = 4
POOL = max(64, DEPTH * 3)
MODEL_SNAPSHOTS = {
    "reranker": (memory.RERANKER, memory.RERANKER_REVISION, "onnx/model.onnx"),
    "potion": ("minishlab/potion-base-8M", "bf8b056651a2c21b8d2565580b8569da283cab23",
               "model.safetensors"),
}
WRAP = textwrap.TextWrapper(width=1200, break_on_hyphens=False)
CONFIGS = {
    "recall": {"mode": "recall"},  # the ranking brain mcp serves, the same for every benchmark
    "bm25": {"mode": "bm25"},
    "rust-hybrid": {"mode": "rust-hybrid"},
    "rust-rerank": {"mode": "rust-hybrid", "rerank": 0.5},
    "session-wide": {"mode": "rust-hybrid", "pool": 180, "depth": 36, "rerank": 0.5},
    "session-window": {"mode": "rust-hybrid", "pool": 180, "depth": 36, "rerank": 0.5,
                       "window": True},
    "session-window-75": {"mode": "rust-hybrid", "pool": 180, "depth": 36, "rerank": 0.75,
                          "window": True},
    "session-wide-75": {"mode": "rust-hybrid", "pool": 180, "depth": 36, "rerank": 0.75},
    "session-mixed": {"mode": "rust-hybrid", "pool": 180, "depth": 36, "rerank": 0.65,
                      "window": True, "context_weight": 0.45},
    "session-logit": {"mode": "rust-hybrid", "pool": 180, "depth": 36, "rerank": 0.65,
                      "temperature": 2.0},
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


def document_lines(document):
    return [
        line for turn in document.turns for part in WRAP.wrap(" ".join(turn.split()))
        for line in (part, "")
    ]


def passage_windows(lines):
    clean, _ = redact_lines(lines)
    positions = [index for index, line in enumerate(clean) if line.strip()]
    return {
        position + 1: "\n".join(clean[neighbor] for neighbor in positions[max(0, cursor - 1):cursor + 2])
        for cursor, position in enumerate(positions)
    }


def index_documents(db, documents):
    db.row_factory = sqlite3.Row
    for statement in store.SCHEMA:
        db.execute(statement)
    mapping = {}
    attributes = SimpleNamespace(st_mtime_ns=0, st_ctime_ns=0, st_size=0)
    for index, document in enumerate(documents):
        file = note_name(index)
        store.add_note(db, file, file, attributes, document_lines(document), DEFAULT_PARSE,
                       source_date=document.date.isoformat())
        mapping[file] = document
    return mapping


def index_sessions(db, documents):
    """One dated note per session, as a chat log is kept, with the BM25 control's lines as passages.

    Those lines have lost their breaks, so they are stored as they are: read as Markdown, a line that happens to
    start with # or a code fence would swallow the messages after it. Returns the document of each passage.
    """
    db.row_factory = sqlite3.Row
    for statement in store.SCHEMA:
        db.execute(statement)
    notes, owners = {}, {}
    for document in documents:
        if document.session not in notes:
            notes[document.session] = db.execute("INSERT INTO notes VALUES (NULL, ?, 0, 0, 0)",
                                                 (note_name(len(notes)),)).lastrowid
        for line in filter(None, document_lines(document)):
            text, _ = redact_text(line)
            chunk = len(owners) + 1
            db.execute("INSERT INTO chunks VALUES (?, ?, ?, ?, '', ?, 0, ?)",
                       (chunk, notes[document.session], chunk, chunk, document.date.isoformat(), text))
            db.execute("INSERT INTO search_text(rowid, body) VALUES (?, ?)", (chunk, text))
            owners[chunk] = document
    return owners


def recalled(db, question):
    """Passages in the order recall ranks them, as hits for the scorer."""
    return [dict(file=chunk) for chunk, _ in recall.rank(db, question.text)]


class QueryReranker:
    """Reuse passage scores across calibration variants of the same query."""

    def __init__(self, model):
        self.model = model
        self.scores = {}

    def rerank(self, query, texts, **options):
        missing = list(dict.fromkeys(text for text in texts if text not in self.scores))
        if missing:
            logits = self.model.rerank(query, missing, **options)
            self.scores.update(zip(missing, logits, strict=True))
        return (self.scores[text] for text in texts)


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
        self.index_seconds = []
        self.index_bytes = []
        self.query_ms = []
        self.question_hashes = []

    def add(self, question, docs, hits, seconds):
        self.query_ms.append(1000 * seconds)
        self.question_hashes.append(digest([question.text, sorted(question.gold)]))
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

    def extend(self, other):
        self.incomplete_gold += other.incomplete_gold
        self.index_seconds.extend(other.index_seconds)
        self.index_bytes.extend(other.index_bytes)
        self.query_ms.extend(other.query_ms)
        self.question_hashes.extend(other.question_hashes)
        for label, rows in other.groups.items():
            self.groups[label].extend(rows)

    def result(self):
        groups = {}
        for label, group in self.groups.items():
            groups[label] = {"queries": len(group)}
            for unit in ("evidence", "session"):
                groups[label][unit] = {
                    metric: round(sum(row[unit][metric] for row in group) / len(group), 8)
                    for metric in group[0][unit]
                }
        performance = {}
        if self.query_ms:
            ordered = sorted(self.query_ms)
            performance = {
                "query_median_ms": round(median(ordered), 3),
                "query_p95_ms": round(ordered[round(0.95 * (len(ordered) - 1))], 3),
                "index_seconds_total": round(sum(self.index_seconds), 3),
                "index_bytes_median": median(self.index_bytes),
                "index_bytes_max": max(self.index_bytes),
            }
        return {"incomplete_gold": self.incomplete_gold, "groups": groups, "performance": performance}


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


def assets(configs):
    kinds = []
    if any(config["mode"] == "rust-hybrid" for config in configs.values()):
        kinds.append("potion")
    if any("rerank" in config for config in configs.values()):
        kinds.append("reranker")
    return {kind: model_snapshot(kind) for kind in kinds}


def rust_scores(paths, documents, questions, configs, scores, reranker):
    environment = {key: value for key, value in os.environ.items() if not key.startswith("BRAIN_")}
    environment["RAYON_NUM_THREADS"] = "2"
    index_started = perf_counter()
    with TemporaryDirectory(prefix="index-", dir=paths["scratch"]) as directory:
        root = Path(directory)
        notes = root / "notes"
        notes.mkdir()
        config = root / "brain.toml"
        config.write_text("", encoding="utf-8")
        environment["XDG_CONFIG_HOME"] = str(root)
        mapping = {note_name(index): document for index, document in enumerate(documents)}
        windows = {} if any(config.get("window") for config in configs.values()) else None
        for name, document in mapping.items():
            lines = document_lines(document)
            (notes / name).write_text("\n".join(lines), encoding="utf-8")
            if windows is not None:
                windows[name] = passage_windows(lines)
        args = [paths["binary"], "--corpus", notes, "--db", root / "index.sqlite3", "--config", config, "--json"]
        dates = {file: item.date for file, item in mapping.items()}
        for command in ("index", "embed"):
            options = ["--model-dir", paths["potion"]] if command == "embed" else []
            subprocess.run([*args, command, *options], check=True, stdout=subprocess.DEVNULL, env=environment)
        elapsed = perf_counter() - index_started
        size = sum(file.stat().st_size for file in root.rglob("*")
                   if file.is_file() and notes not in file.parents and file != config)
        for name in configs:
            scores[name].index_seconds.append(elapsed)
            scores[name].index_bytes.append(size)
        for question in questions:
            hits_by_pool, groups = {}, {}
            cached = QueryReranker(reranker)
            for name, config in configs.items():
                started = perf_counter()
                pool = config.get("pool", POOL)
                if pool not in hits_by_pool:
                    ranking = json.loads(subprocess.check_output([
                        *args, "find", "--hybrid", "--model-dir", paths["potion"], "--limit", str(pool),
                        "--", question.text,
                    ], text=True, env=environment))
                    if ranking["mode"] != "potion-hybrid":
                        raise ValueError("Rust binary did not use Potion hybrid retrieval")
                    hits_by_pool[pool] = ranking["hits"]
                results = hits_by_pool[pool]
                if "rerank" in config:
                    if pool not in groups:
                        groups[pool] = memory.merge([], results, question.text, as_of=question.as_of,
                                                    dates=dates, dense_weight=1)
                    results = memory.rerank(groups[pool], question.text, cached, weight=config["rerank"],
                                            depth=config.get("depth", 24),
                                            windows=windows if config.get("window") else None,
                                            context_weight=config.get("context_weight", 1.0),
                                            temperature=config.get("temperature"))
                scores[name].add(question, mapping, results, perf_counter() - started)


def score_rows(name, rows, configs, paths):
    reranker = memory.load_reranker(model_path=paths["reranker"]) if "reranker" in paths else None
    cases = longmemeval_cases(rows) if name == "longmemeval-s" else locomo_cases(rows)
    scores = {config: Score() for config in configs}
    rust_configs = {key: config for key, config in configs.items() if config["mode"] == "rust-hybrid"}
    total = len(rows) if name == "longmemeval-s" else sum(len(row["qa"]) for row in rows)
    scored = 0
    for count, (documents, questions) in enumerate(cases, 1):
        if count % 10 == 0:
            print(f"{name}: processed {count - 1} of {len(rows)} assigned histories", file=sys.stderr)
        if not questions:
            continue
        scored += len(questions)
        if rust_configs:
            rust_scores(paths, documents, questions, rust_configs, scores, reranker)
        for key in configs.keys() - rust_configs:
            started = perf_counter()
            with closing(sqlite3.connect(":memory:")) as db:
                if key == "recall":
                    mapping = index_sessions(db, documents)
                    hybrid.embed(db, install=True)
                else:
                    mapping = index_documents(db, documents)
                scores[key].index_seconds.append(perf_counter() - started)
                pages, size = (db.execute(f"PRAGMA page_{part}").fetchone()[0] for part in ("count", "size"))
                scores[key].index_bytes.append(pages * size)
                for question in questions:
                    started = perf_counter()
                    hits = recalled(db, question) if key == "recall" else search.lexical(db, question.text, POOL)
                    scores[key].add(question, mapping, hits, perf_counter() - started)
    return scores, total - scored


def evaluate(name, rows, configs, paths, receipts=None):
    if paths and len(rows) > 1:
        # Fixed shards keep embedding batches independent of worker scheduling.
        workers = min(LONGMEMEVAL_WORKERS, len(rows))
        with ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn")) as pool:
            futures = [
                pool.submit(score_rows, name, rows[start::workers], configs, paths)
                for start in range(workers)
            ]
            parts = [future.result() for future in futures]
    else:
        parts = [score_rows(name, rows, configs, paths)]
    scores = {key: Score() for key in configs}
    for part, _ in parts:
        for key, score in part.items():
            scores[key].extend(score)
    if receipts is not None:
        for key, score in scores.items():
            with (receipts / f"{name}-{key}.jsonl").open("x") as output:
                for fingerprint, ms, metrics in zip(score.question_hashes, score.query_ms,
                                                    score.groups["overall"], strict=True):
                    print(json.dumps(dict(question=fingerprint, ms=ms, **metrics)), file=output)
    excluded = sum(count for _, count in parts)
    return {key: {**score.result(), "excluded_questions": excluded} for key, score in scores.items()}


def implementation():
    source = ROOT / "src" / "brain_cli"
    files = [*sorted(source.glob("*.py")), source / "query_unicode.txt"]
    files.extend(ROOT / "bench" / name for name in (
        "memory.py", "memory_splits.py", "memory-splits.json", "quora_splits.py"
    ))
    return digest({str(file.relative_to(ROOT)): hashlib.sha256(file.read_bytes()).hexdigest() for file in files})


def run(name, args):
    configs = {key: CONFIGS[key] for key in dict.fromkeys(args.config or ("bm25", "recall"))}
    if any(config["mode"] == "rust-hybrid" for config in configs.values()) and args.rust_bin is None:
        raise ValueError("Rust profiles require --rust-bin pointing to a built brain executable")
    if args.fetch:
        fetch_data(name, args.directory)
    rows = checked_split(name, args.directory, args.split,
                         tuning_sources=(Path(__file__), ROOT / "src/brain_cli/memory.py", ROOT / "src/brain_cli/recall.py"))
    ledger = args.directory / "test-runs.jsonl"
    specs = {
        key: {
            "benchmark": name, "dataset_sha256": DATASETS[name][1], "configuration": config,
            "implementation": implementation(),
        }
        for key, config in configs.items()
    }
    paths = assets(configs)
    if "potion" in paths:
        paths["binary"] = str(args.rust_bin.resolve(strict=True))
        paths["scratch"] = str(args.directory.resolve())
    if args.split == "dev":
        return evaluate(name, rows, configs, paths)

    status = subprocess.check_output(
        ["git", "status", "--porcelain", "--", "bench", "src/brain_cli", "rust"], cwd=ROOT, text=True
    )
    if status:
        raise ValueError("commit the benchmark and search code before held-out evaluation")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    versions = {"python": sys.version.split()[0], "sqlite": sqlite3.sqlite_version}
    for package in ("fastembed", "numpy", "onnxruntime", "tokenizers"):
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            pass
    if "binary" in paths:
        with Path(paths["binary"]).open("rb") as handle:
            versions["rust_bin_sha256"] = hashlib.file_digest(handle, "sha256").hexdigest()
    log_tests(ledger, [(spec, {"config": key, "revision": revision, "versions": versions})
                       for key, spec in specs.items()], "started")
    try:
        results = evaluate(name, rows, configs, paths, args.directory if args.receipts else None)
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
    parser.add_argument("--rust-bin", type=Path, help="path to the built Rust brain executable")
    parser.add_argument("--fetch", action="store_true", help="download missing public inputs")
    parser.add_argument("--receipts", action="store_true", help="save per-question test metrics without text")
    parser.add_argument("--split", default="dev", choices=("dev", "test"))
    parser.add_argument("--config", action="append", choices=CONFIGS)
    args = parser.parse_args()
    output = {name: run(name, args) for name in dict.fromkeys(args.benchmark or DATASETS)}
    print(json.dumps(output, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
