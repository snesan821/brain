"""The raw-log comparison and scoring need no downloaded tests or model access."""
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench/dolphin"))
import history
import report


def test_raw_history_and_read_only_control(tmp_path):
    path = tmp_path / "index"
    raw = ["maple route " * 9, "maple route changed today", "route only"]
    with sqlite3.connect(path) as db:
        history.build(db, [dict(id=f"{i:06}", messages=[text], narrative_date=f"2020-01-0{i}")
                           for i, text in enumerate(raw, 1)])
    db.close()
    db = history.connect(path)
    try:
        assert [r[0] for r in db.execute("SELECT text FROM chunks ORDER BY id")] == raw
        with pytest.raises(sqlite3.OperationalError):
            db.execute("DELETE FROM chunks")
        text = history.brain.Session().answer(db, "maple route", ["changed"], limit=1)
        assert text.splitlines()[1].startswith("[log:2 2020-01-02] maple route changed")
    finally:
        db.close()


def test_failures_count_and_usage_is_inclusive():
    row = dict(arm="brain", stage="final", task="001", passed=True, seconds=15,
               search_ms=[1, 3], persona="alex", usage=dict(input_tokens=4000,
               cached_input_tokens=1000, cache_write_input_tokens=0, output_tokens=1000,
               reasoning_output_tokens=500))
    other = dict(row, persona="morgan", passed=False, search_ms=[])
    result = next(r for r in report.chart([row, other]) if r["split"] == "held")
    assert result["pct"] == 50 and result["effective"] == 25
    assert result["tokens"] == 10000 and result["usd"] == pytest.approx(.00364)
    assert result["search_p95_ms"] == pytest.approx(2.9)
    assert result["status"] == "partial"
    assert not any(r["split"] == "all" for r in report.chart([row, other]))
    retry = dict(other, interruption={"seconds": 360, "usage": None}, seconds=375)
    assert report.summary([row, retry])["attempts_missing_usage"] == 1
    assert report.summary([row, retry])["effective"] == 6.25
    assert report.summary([other])["search_p50_ms"] is None
    with pytest.raises(ValueError):
        list(report.chart([row, row]))
    with pytest.raises(ValueError):
        list(report.chart([dict(row, task="201")]))


def test_published_totals_match_numeric_receipts():
    tasks = report.read_csv("published-tasks.csv")
    for row in report.read_csv("published.csv"):
        if not row["effective"]:
            assert not row["tokens"]
            continue
        sample = [r for r in tasks if r["system"] == row["system"]]
        passed = sum(r["passed"] == "True" for r in sample)
        assert len(sample) == 600 and passed == int(row["passed"])
        seconds = sum(float(r["seconds"]) for r in sample)
        tokens = sum(int(r["tokens"]) for r in sample)
        assert report.effective(passed, len(sample), seconds, tokens) == pytest.approx(float(row["effective"]))


def test_beam_uses_only_unique_referenced_turns():
    import beam
    turn = dict(role="user", content="example ->-> 1,2", time_anchor="May-12-2024", id=3)
    chat = [[turn, dict(turn, id=4), dict(turn, id=4), dict(turn, id=5)]]
    probes = {"example": [
        dict(question="one", source_chat_ids={"old": [3], "new": [[5]]}),
        dict(question="two", source_chat_ids=[4]),
        dict(question="three"),
    ]}
    first, second, third = beam.conversation(chat, probes)
    assert first[0][0].turns == ("user: example",)
    assert first[1].gold == {"3", "5"} and first[2] == ""
    assert second[2] == "ambiguous_ids"
    assert third[2] == "no_ids"


def test_committed_action_totals_recompute_from_turns():
    import json
    rows = list(map(json.loads, (report.HERE / "tasks.jsonl").read_bytes().splitlines()))
    totals = json.loads((report.HERE / "results.json").read_bytes())
    for actual, expected in zip(report.chart(rows), totals, strict=True):
        assert actual == pytest.approx(expected)
    for row in rows:
        usage = row["usage"]
        assert 0 <= usage["cached_input_tokens"] + usage["cache_write_input_tokens"] <= usage["input_tokens"]
        assert 0 <= usage["reasoning_output_tokens"] <= usage["output_tokens"]
        assert row["judge"] == "graded locally"
        assert type(row["passed"]) is bool and row["seconds"] > 0
        if row["arm"] == "none":
            assert row["search_ms"] == []


def test_collection_without_local_grades_preserves_receipts(tmp_path, monkeypatch):
    monkeypatch.setattr(report, "HERE", tmp_path)
    monkeypatch.setattr(sys, "argv", ["report.py", "--collect"])
    receipts = tmp_path / "tasks.jsonl"
    receipts.write_text("keep\n")
    with pytest.raises(ValueError, match="no local task results"):
        report.main()
    assert receipts.read_text() == "keep\n"


def test_incomplete_beam_history_cannot_replace_report(tmp_path, monkeypatch):
    import beam
    monkeypatch.setattr(beam, "WORK", tmp_path)
    monkeypatch.setattr(beam, "HERE", tmp_path)
    (tmp_path / "100K-0.jsonl").touch()
    with pytest.raises(ValueError, match="incomplete BEAM history"):
        beam.collect()
    assert not (tmp_path / "beam.jsonl").exists()


def passages(path):
    """Four dated passages, as history.build_brain stores them, without vectors."""
    with sqlite3.connect(path) as db:
        for statement in history.store.SCHEMA:
            db.execute(statement)
        db.execute("INSERT INTO notes VALUES (1,'log',0,0,0)")
        for i, text in enumerate(["the kiln", "user: the kiln and the maple", "bread", "Thanks, Robin Vale"], 1):
            db.execute("INSERT INTO chunks VALUES (?,1,?,?,'',?,0,?)", (i, i, i, f"2020-01-0{i}", text))
            db.execute("INSERT INTO search_text(rowid,body) VALUES (?,?)", (i, text))
    db.close()


def test_the_matched_arm_ranks_by_plain_bm25(tmp_path):
    passages(tmp_path / "index")
    db = history.connect(tmp_path / "index")
    try:
        ranked = history.plain_rank(db, "Kiln", ["maple kiln"], encoder=None, words_only=True)
        expected = db.execute("SELECT rowid, -bm25(search_text) FROM search_text WHERE search_text MATCH 'kiln OR maple' "
                              "ORDER BY bm25(search_text)").fetchall()
        assert ranked == [tuple(row) for row in expected] and [chunk for chunk, _ in ranked] == [2, 1]
        assert [chunk for chunk, _ in history.plain_rank(db, "kiln maple", until="2020-01-01")] == [1]
        assert history.plain_rank(db, "") == []
    finally:
        db.close()
    assert history.store_of("brain") is history.store_of("sqlite-matched") is history.build_brain
    assert history.store_of("sqlite-name") is history.store_of("sqlite") is history.build


def test_the_judge_cannot_tell_the_arms_apart_by_cites():
    text = ('{"body": "It was 250ms (log:12, log:40), then [log:7] less. See log:9. (Also matching, shown earlier: log:3)'
            ' (from memory)"}')
    assert history.hide_arm(text) == '{"body": "It was 250ms, then less. See an earlier note.  (from memory)"}'
