"""Keep benchmark evidence isolated and test attempts auditable."""

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from memory_splits import (check_isolation, check_source_literals, checked_split, isolated_calibration,
                           log_tests, manifest, partition, split_groups)


def case(key, question, source, content):
    return {
        "question_id": key, "question": question, "answer_session_ids": [source],
        "haystack_session_ids": [source],
        "haystack_sessions": [[{"role": "user", "content": content}]],
        "haystack_dates": ["2024/01/01"],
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


@pytest.mark.parametrize("use", ["calibration", "prompt_examples", "tuning"])
@pytest.mark.parametrize(("sample", "match"), [
    (case("test", "Different wording?", "other", "Different transcript."), "query ID"),
    (case("other", "THE held-out question", "other", "Different transcript."), "query text"),
    (case("other", "Different wording?", "session", "Different transcript."), "held-out session"),
    (case("other", "Different wording?", "other", "Held-out  transcript."), "held-out session"),
    (case("other", "Different wording?", "other", "She asked: the held-out question?"), "question appears"),
])
def test_leak_guard_checks_questions_and_all_sessions(use, sample, match):
    heldout = case("test", "The held-out question?", "gold", "Gold text.")
    heldout["haystack_session_ids"].append("session")
    heldout["haystack_sessions"].append([{"role": "user", "content": "Held-out transcript."}])
    with pytest.raises(ValueError, match=match):
        check_isolation("longmemeval-s", [heldout], **{use: [sample]})


def test_calibration_loses_shared_distractors_and_questions_with_shared_gold():
    heldout = case("test", "Test question?", "heldout", "Held-out evidence.")
    calibration = case("dev", "Development question?", "dev", "Safe evidence.")
    calibration["haystack_session_ids"].append("alias")
    calibration["haystack_sessions"].append(heldout["haystack_sessions"][0])
    calibration["haystack_dates"].append("2024/01/02")
    lost_gold = case("drop", "Another question?", "alias", "Held-out evidence.")
    isolated = isolated_calibration("longmemeval-s", [calibration, lost_gold], [heldout])
    assert isolated == [case("dev", "Development question?", "dev", "Safe evidence.")]
    assert len(calibration["haystack_sessions"]) == 2
    check_isolation("longmemeval-s", [heldout], calibration=isolated)


def test_locomo_session_text_cannot_cross_conversation_ids():
    dialog = [{"speaker": "Lee", "text": "Hello, welcome to the conversation."}]
    heldout = {"sample_id": "one", "qa": [], "conversation": {"session_1": dialog}}
    calibration = {"sample_id": "two", "qa": [], "conversation": {"session_6": dialog}}
    with pytest.raises(ValueError, match="held-out session"):
        check_isolation("locomo", [heldout], calibration=[calibration])


@pytest.mark.parametrize(("literal", "match"), [
    ("Example: THE held-out question?", "held-out question"),
    ("A prefix. Held-out evidence. A suffix.", "held-out session"),
    ("heldout", "held-out session"),
])
def test_leak_guard_checks_inline_prompt_and_tuning_literals(tmp_path, literal, match):
    source = tmp_path / "tuner.py"
    source.write_text(f"example = {literal!r}\n")
    heldout = case("test", "The held-out question?", "heldout", "Held-out evidence.")
    with pytest.raises(ValueError, match=match):
        check_source_literals("longmemeval-s", [heldout], [source])


@pytest.mark.parametrize(("name", "calibration_size", "test_size"), [
    ("longmemeval-s", 56, 389),
    ("locomo", 2, 8),
])
def test_pinned_inputs_have_disjoint_calibration(name, calibration_size, test_size):
    if "MEMORY_BENCHMARK_DATA" not in os.environ:
        pytest.skip("set MEMORY_BENCHMARK_DATA to check the pinned datasets")
    directory = Path(os.environ["MEMORY_BENCHMARK_DATA"])
    root = Path(__file__).resolve().parents[1]
    calibration = checked_split(
        name, directory, "dev", tuning_sources=(root / "bench/memory.py", root / "src/brain_cli/memory.py")
    )
    test = checked_split(name, directory, "test")
    assert (len(calibration), len(test)) == (calibration_size, test_size)
    if name == "longmemeval-s":
        assert sum(not row["question_id"].endswith("_abs") for row in test) == 367


def test_an_interrupted_test_still_consumes_an_attempt(tmp_path):
    path = tmp_path / "test.jsonl"
    run = {"benchmark": "locomo", "config": {"mode": "bm25"}, "implementation": "first"}
    log_tests(path, [(run, {})], "started")
    with pytest.raises(ValueError, match="already attempted"):
        log_tests(path, [({**run, "implementation": "second"}, {})], "started")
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
