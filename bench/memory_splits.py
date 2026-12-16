"""Pin corpus bytes, separate development from test, and reserve test runs."""

import ast
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from quora_splits import fingerprint, guard, ledger, normalized_text

DATASETS = {
    "longmemeval-s": (
        "https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/"
        "98d7416c24c778c2fee6e6f3006e7a073259d48f/longmemeval_s_cleaned.json?download=true",
        "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442",
    ),
    "locomo": (
        "https://raw.githubusercontent.com/snap-research/locomo/"
        "3eb6f2c585f5e1699204e3c3bdf7adc5c28cb376/data/locomo10.json",
        "79fa87e90f04081343b8c8debecb80a9a6842b76a7aa537dc9fdf651ea698ff4",
    ),
}
LOCK = Path(__file__).with_name("memory-splits.json")
SEED = "brain-memory-v1"


def digest(value):
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def read_data(name, directory):
    path = directory / f"{name}.json"
    with path.open("rb") as handle:
        if hashlib.file_digest(handle, "sha256").hexdigest() != DATASETS[name][1]:
            raise ValueError(f"{name} input checksum differs from the pinned release")
        handle.seek(0)
        return json.load(handle)


def session_fingerprint(turns):
    return digest([(turn.get("role", turn.get("speaker")), " ".join(
        turn.get("content", turn.get("text", "")).split()
    )) for turn in turns])


def sessions(name, row):
    if name == "longmemeval-s":
        yield from zip(row["haystack_session_ids"], row["haystack_sessions"], strict=True)
    else:
        for key, turns in row["conversation"].items():
            if key.startswith("session_") and key.removeprefix("session_").isdigit():
                yield f"{row['sample_id']}:{key}", turns


def split_groups(rows):
    """Keep connected LongMemEval questions together if they share gold sessions."""
    parents = {row["question_id"]: row["question_id"] for row in rows}
    owner = {}

    def root(key):
        while parents[key] != key:
            key = parents[key]
        return key

    for row in rows:
        keys = {("question", fingerprint(row["question"]))}
        gold = set(row["answer_session_ids"])
        for source, turns in zip(row["haystack_session_ids"], row["haystack_sessions"], strict=True):
            if source in gold:
                keys.add(("id", source))
                keys.add(("content", digest([(turn["role"], turn["content"]) for turn in turns])))
        key = row["question_id"]
        for match in sorted(keys):
            left, right = sorted((root(key), root(owner.setdefault(match, key))))
            parents[right] = left
    return {key: root(key) for key in parents}


def partition(name, data):
    splits = {"dev": [], "test": []}
    if name == "longmemeval-s":
        members = split_groups(data)
        for row in data:
            group = members[row["question_id"]]
            split = "dev" if int(digest([SEED, group]), 16) % 5 == 0 else "test"
            splits[split].append(row)
    else:
        conversations = sorted(data, key=lambda row: hashlib.sha256(
            (SEED + ":" + row["sample_id"]).encode()).digest())
        splits = {"dev": conversations[:2], "test": conversations[2:]}
    return splits


def split_questions(name, rows):
    if name == "longmemeval-s":
        return [{"id": row["question_id"], "text": row["question"]} for row in rows]
    return [{"id": f"{row['sample_id']}:{index}", "text": item["question"]}
            for row in rows for index, item in enumerate(row["qa"])]


def split_ledger(name, rows):
    return ledger(split_questions(name, rows))


def session_keys(name, rows):
    ids, texts = set(), set()
    for row in rows:
        for key, turns in sessions(name, row):
            ids.add(key)
            texts.add(session_fingerprint(turns))
    return ids, texts


def isolated_calibration(name, rows, test):
    if name == "locomo":
        return rows
    test_ids, test_texts = session_keys(name, test)
    calibration = []
    for row in rows:
        keep = [key not in test_ids and session_fingerprint(turns) not in test_texts
                for key, turns in sessions(name, row)]
        columns = ("haystack_session_ids", "haystack_sessions", "haystack_dates")
        filtered = {key: [value for value, allowed in zip(row[key], keep, strict=True) if allowed]
                    for key in columns}
        if set(row["answer_session_ids"]).issubset(filtered["haystack_session_ids"]):
            calibration.append({**row, **filtered})
    return calibration


def check_isolation(name, test, *, calibration=(), prompt_examples=(), tuning=()):
    questions = split_questions(name, test)
    test_questions = ledger(questions)
    phrases = sorted({normalized_text(row["text"]) for row in questions} - {""})
    question_text = re.compile(
        r"(?<!\S)(?:" + "|".join(map(re.escape, phrases)) + r")(?!\S)"
    ) if phrases else None
    test_ids, test_texts = session_keys(name, test)
    for label, rows in (("calibration", calibration), ("prompt examples", prompt_examples),
                        ("tuning", tuning)):
        try:
            guard(split_ledger(name, rows), test_questions)
        except ValueError as error:
            raise ValueError(f"{label}: {error}") from error
        ids, texts = session_keys(name, rows)
        if ids & test_ids or texts & test_texts:
            raise ValueError(f"held-out session appears in {label}")
        if question_text and any(
            question_text.search(normalized_text(turn.get("content", turn.get("text", ""))))
            for row in rows for _, turns in sessions(name, row) for turn in turns
        ):
            raise ValueError(f"held-out question appears in a {label} transcript")


def check_source_literals(name, test, paths):
    """Catch held-out text embedded directly in the ranker or tuning source."""
    literals = []
    for path in paths:
        strings = [node for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                   if isinstance(node, ast.Constant) and isinstance(node.value, str)]
        literals.extend(node.value for node in sorted(strings, key=lambda node: (node.lineno, node.col_offset)))
    ids = set(literals)
    source = " " + normalized_text(" ".join(literals)) + " "

    def present(text):
        normalized = normalized_text(text)
        return bool(normalized) and f" {normalized} " in source

    if any(row["id"] in ids or present(row["text"]) for row in split_questions(name, test)):
        raise ValueError("held-out question appears in prompt or tuning source")
    for row in test:
        for key, turns in sessions(name, row):
            text = " ".join(turn.get("content", turn.get("text", "")) for turn in turns)
            if key in ids or present(text):
                raise ValueError("held-out session appears in prompt or tuning source")


def manifest(name, splits):
    ledgers = {key: split_ledger(name, rows) for key, rows in splits.items()}
    guard(ledgers["dev"], ledgers["test"])
    for split, entries in ledgers.items():
        if len(entries) != len({entry[0] for entry in entries}):
            raise ValueError(f"{name} contains duplicate IDs in {split}")
    return {split: {"queries": len(entries), "sha256": digest(entries)}
            for split, entries in ledgers.items()}


def checked_split(name, directory, split, *, tuning_sources=()):
    splits = partition(name, read_data(name, directory))
    locked = json.loads(LOCK.read_text())[name]
    if manifest(name, splits) != {key: locked[key] for key in splits}:
        raise ValueError(f"{name} split membership or ordering differs from the committed ledger")
    if tuning_sources:
        check_source_literals(name, splits["test"], tuning_sources)
    if split == "test":
        return splits[split]
    calibration = isolated_calibration(name, splits["dev"], splits["test"])
    check_isolation(name, splits["test"], calibration=calibration)
    if calibration_manifest(name, calibration) != locked["calibration"]:
        raise ValueError(f"{name} calibration differs from the committed ledger")
    return calibration


def calibration_manifest(name, rows):
    session_rows = [[(key, session_fingerprint(turns)) for key, turns in sessions(name, row)]
                    for row in rows]
    questions = split_ledger(name, rows)
    return {"queries": len(questions), "sessions": sum(map(len, session_rows)),
            "sha256": digest([questions, session_rows])}


def log_tests(path, specifications, status):
    """Reserve a batch under one lock before any held-out retrieval."""
    import fcntl

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        handle.seek(0)
        history = [json.loads(line) for line in handle if line.strip()]
        timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        new = []
        for specification, details in specifications:
            identity = {key: value for key, value in specification.items() if key != "implementation"}
            events = [event["status"] for event in history + new
                      if all(event["run"].get(key) == value for key, value in identity.items())]
            if status == "started" and events:
                raise ValueError("test config already attempted in this ledger")
            if status != "started" and events != ["started"]:
                raise ValueError("test config has no open attempt in this ledger")
            new.append({"run": specification, "status": status, "time": timestamp, **details})
        handle.write("".join(json.dumps(event, sort_keys=True) + "\n" for event in new))
        handle.flush()
        os.fsync(handle.fileno())
