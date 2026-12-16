"""Reproduce and verify the calibration and held-out Quora splits."""

import csv
import hashlib
import json
import random
import re
import unicodedata
from pathlib import Path

LOCK = Path(__file__).with_name("quora-splits.json")
INPUTS = {
    "q1000.json": "40800a3d76996800d7161835a329f7ec76202eee382ff17bcb5e91111834db2f",
    "quora/queries.jsonl": "760e53709ef5ae73e82a3a651111c49dfb837b3a2f803559b79246b57187a14b",
    "quora/qrels/dev.tsv": "9a53340e9703f5a529d3d1a0a573387e8255e10d656953d30df03736a859e409",
    "quora/qrels/test.tsv": "3c5b3e6bd9a26ecf67271bf0f856aa87cc4e71fa3665b32cc0ec906d7711fddb",
    "quora/corpus.jsonl": "e2586c8e2f09c994a03d8e77842072b0f67f6f48403768be745157579d74aae4",
}


def normalized_text(text):
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(re.findall(r"[^\W_]+", normalized))


def fingerprint(text):
    return hashlib.sha256(normalized_text(text).encode()).hexdigest()


def ledger(rows):
    return [[str(row["id"]), fingerprint(row["text"])] for row in rows]


def guard(calibration, test):
    for column, label in [(0, "query ID"), (1, "normalized query text")]:
        overlap = {row[column] for row in calibration} & {row[column] for row in test}
        if overlap:
            raise ValueError(f"Held-out {label} appears in calibration ({len(overlap)} overlaps)")


def qrels(path):
    relevant = {}
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            if (score := int(row["score"])) > 0:
                relevant.setdefault(row["query-id"], {})[row["corpus-id"]] = score
    return relevant


def read_data(data, *, verify_corpus=False):
    for name, digest in INPUTS.items():
        if name.endswith("/corpus.jsonl") and not verify_corpus:
            continue
        with (data / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError(f"Input checksum mismatch: {name}")

    quora = data / "quora"
    with (quora / "queries.jsonl").open(encoding="utf-8") as stream:
        texts = {row["_id"]: row["text"] for row in map(json.loads, stream)}

    def sample(relevant, seed, count, exclude_ids=(), exclude_texts=()):
        candidates = [
            key for key in sorted(relevant, key=int)
            if key not in exclude_ids and fingerprint(texts[key]) not in exclude_texts
        ]
        random.Random(seed).shuffle(candidates)
        return [{"id": key, "text": texts[key], "rel": relevant[key]}
                for key in candidates[:count]]

    test = sample(qrels(quora / "qrels/test.tsv"), 42, 1000)
    if test != json.loads((data / "q1000.json").read_text(encoding="utf-8")):
        raise ValueError("Held-out split differs from the original q1000.json")
    calibration = sample(qrels(quora / "qrels/dev.tsv"), 43, 512,
                         {row["id"] for row in test}, {fingerprint(row["text"]) for row in test})
    guard(ledger(calibration), ledger(test))
    return calibration, test


def load_split(data, split, *, verify_corpus=False):
    calibration, test = read_data(data, verify_corpus=verify_corpus)
    actual = {"calibration": ledger(calibration), "test": ledger(test)}
    if actual != json.loads(LOCK.read_text(encoding="utf-8")):
        raise ValueError("Query membership or order differs from the committed split")
    return {"calibration": calibration, "test": test}[split]
