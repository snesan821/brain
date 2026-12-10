"""Keep benchmark evidence isolated and test attempts auditable."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from memory_splits import log_tests, manifest, partition, split_groups


def case(key, question, source, content):
    return {
        "question_id": key, "question": question, "answer_session_ids": [source],
        "haystack_session_ids": [source],
        "haystack_sessions": [[{"role": "user", "content": content}]],
    }


def test_shared_evidence_and_normalized_questions_stay_together():
    cases = [
        case("a", "Was it enough?", "s1", "first"),
        case("b", "When was it?", "s1", "second"),
        case("c", "Who was there?", "s2", "second"),
        case("d", "WHO was there", "s3", "third"),
        case("e", "Independent?", "s4", "fourth"),
    ]
    assert split_groups(cases) == dict.fromkeys("abcd", "a") | {"e": "e"}
    splits = partition("longmemeval-s", cases)
    manifest("longmemeval-s", splits)
    assert all(sum(row in split for row in cases[:4]) in (0, 4) for split in splits.values())


def test_conversation_partition_refuses_query_text_overlap():
    data = [{"sample_id": str(i), "qa": [{"question": "Repeated?"}]} for i in range(10)]
    splits = partition("locomo", data)
    assert set(row["sample_id"] for row in splits["dev"]).isdisjoint(
        row["sample_id"] for row in splits["test"]
    )
    with pytest.raises(ValueError, match="normalized query text"):
        manifest("locomo", splits)


def test_an_interrupted_test_still_consumes_an_attempt(tmp_path):
    path = tmp_path / "test.jsonl"
    run = {"benchmark": "locomo", "config": {"mode": "bm25"}}
    log_tests(path, [(run, {})], "started")
    with pytest.raises(ValueError, match="already attempted"):
        log_tests(path, [(run, {})], "started")
    log_tests(path, [(run, {"queries": 17})], "completed")
    with pytest.raises(ValueError, match="no open attempt"):
        log_tests(path, [(run, {})], "completed")
    events = [json.loads(line) for line in path.read_text().splitlines()]
    assert [event["status"] for event in events] == ["started", "completed"]
    assert events[1]["queries"] == 17


def test_duplicate_reservation_does_not_claim_new_configs(tmp_path):
    path = tmp_path / "test.jsonl"
    taken, fresh = {"config": "taken"}, {"config": "fresh"}
    log_tests(path, [(taken, {})], "started")
    with pytest.raises(ValueError, match="already attempted"):
        log_tests(path, [(fresh, {}), (taken, {})], "started")
    assert len(path.read_text().splitlines()) == 1
    log_tests(path, [(fresh, {})], "started")
