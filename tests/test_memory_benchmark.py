"""Test scoring units and the boundary between history and answer labels."""

import json
import sqlite3
import sys
from pathlib import Path
from datetime import date

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
import memory as benchmark
from brain_cli import memory, search
from memory_reference import LOCAL_CONTROLS, summarize_local


def test_longmemeval_projects_transcripts_and_masks_answer_metadata():
    row = {
        "question_id": "case",
        "question": "Where did I go?",
        "question_type": "single-session-user",
        "question_date": "2024/10/01 (Tue) 10:00",
        "answer": "Do not index answer fields",
        "answer_session_ids": ["answer_hidden"],
        "haystack_session_ids": ["answer_hidden", "distractor"],
        "haystack_dates": ["2024/09/28 (Sat) 13:00", "2024/09/29 (Sun) 12:00"],
        "haystack_sessions": [
            [{"role": "user", "content": "I went kayaking in the marsh.", "has_answer": True}],
            [{"role": "assistant", "content": "Have a good weekend."}],
        ],
    }
    (docs, questions), = benchmark.longmemeval_cases([row])
    with sqlite3.connect(":memory:") as db:
        mapping = benchmark.index_documents(db, docs)
        assert not search.lexical(db, "hidden", 5)
        assert not search.lexical(db, "fields", 5)
        hits = search.lexical(db, "kayaking", 5)
    assert benchmark.unique_sources(hits * 2, mapping, "evidence") == ["answer_hidden"]
    assert questions[0].gold == {"answer_hidden"}


def test_hit_fractional_and_strict_recall_use_distinct_evidence_ids():
    result = benchmark.measures(["some distractor", "A", "B"], frozenset({"A", "B", "C"}))
    assert result["any@1"] == 0
    assert result["any@5"] == 1
    assert result["recall@5"] == pytest.approx(2 / 3)
    assert result["all@5"] == 0
    assert 0 < result["ndcg@5"] < 1


def test_archived_controls_match_held_out_gold_and_deduplicate_ranks(tmp_path):
    query = dict(id="q", gold=["s", "t"], ranked=["s"] * 5 + ["t"], latency_ms=1)
    for control in LOCAL_CONTROLS:
        base = tmp_path / f"longmemeval-s--{control}"
        base.with_suffix(".queries.json").write_text(json.dumps([query]))
        base.with_suffix(".json").write_text(json.dumps(dict(index_bytes=10, index_seconds=1, corpora=2)))
    heldout = [dict(question_id="q", answer_session_ids=["s", "t"])]
    scores = summarize_local(tmp_path, heldout)
    assert set(scores) == set(LOCAL_CONTROLS)
    assert scores["bm25"]["all@5"] == 1
    with pytest.raises(ValueError, match="gold session IDs"):
        summarize_local(tmp_path, [dict(question_id="q", answer_session_ids=["different"])])


def test_reranking_uses_only_candidate_text_and_preserves_its_citation():
    hits = [dict(file="note.md", line=1, date="2024-04-01", heading="", text="Cats", score=5),
            dict(file="note.md", line=2, date="2024-04-01", heading="", text="Dogs", score=4),
            dict(file="other.md", line=1, date=None, heading="", text="Goldfish", score=3)]
    groups = memory.merge(hits, hits, "What about pets in 2024?", as_of=date(2024, 5, 1))

    class DogsFirst:
        def rerank(self, query, passages, **_):
            assert query == "What about pets in 2024?"
            return (6 if "Dogs" in passage else -2 for passage in passages)

    ranked = memory.rerank(groups, "What about pets in 2024?", DogsFirst(), weight=0.8)
    assert [(hit["file"], hit["line"]) for hit in ranked] == [("note.md", 2), ("other.md", 1)]
    assert memory.rewrite("What did I have for dinner?") == "dinner"


def test_passage_window_preserves_order_and_passage_cite():
    lines = ["Earlier turn", "", "Matching turn", "", "Later turn", "", "More conversation"]
    windows = benchmark.passage_windows(lines)
    hit = dict(file="note.md", line=3, date=None, heading="", text=lines[2], score=1)

    class Reranker:
        def rerank(self, query, texts, **options):
            assert texts == ["\nEarlier turn\nMatching turn\nLater turn"]
            return [1]

    ranked = memory.rerank([[hit]], "Question", Reranker(), windows={"note.md": windows})
    assert ranked == [hit]


def test_reranker_can_keep_evidence_local_when_context_favors_its_neighbor():
    hits = [dict(file="a.md", line=1, heading="", text="Earlier turn", score=0.5),
            dict(file="b.md", line=1, heading="", text="Matching turn", score=0.5)]
    contexts = {"a.md": "Context favors the first turn", "b.md": "Other context"}

    class Reranker:
        def rerank(self, query, texts, **options):
            return (10 if "favors" in text or text == "\nMatching turn" else -10 for text in texts)

    groups = [[hit] for hit in hits]
    assert memory.rerank(groups, "Question", Reranker(), contexts=contexts)[0] == dict(hits[0], score=0.75)
    ranked = memory.rerank(groups, "Question", Reranker(), contexts=contexts,
                           context_weight=0.25, temperature=2)
    assert ranked[0]["file"] == "b.md"
    assert 0.25 < ranked[-1]["score"] < ranked[0]["score"] < 0.75


def test_memory_command_api_returns_existing_citations(tmp_path, monkeypatch):
    from brain_cli import commands, hybrid, store
    from brain_cli.settings import Settings

    corpus = tmp_path / "notes"
    corpus.mkdir()
    (corpus / "trip.md").write_text("# 2024-04-01\n\nI went kayaking.\n")
    path = tmp_path / "index.sqlite3"
    settings = Settings(corpus, path)
    store.index(settings)

    class FixedReranker:
        def rerank(self, query, passages, **_):
            return (1 for _ in passages)

    monkeypatch.setattr(hybrid, "semantic", search.lexical)
    monkeypatch.setattr(memory, "load_reranker", FixedReranker)
    result = commands.find(settings, "Where did I go kayaking?", use_memory=True)
    assert result["mode"] == "memory"
    assert result["hits"][0]["cite"] == "trip.md:3"
    assert result["hits"][0]["date"] == "2024-04-01"


def test_relative_time_boost_uses_query_date():
    hits = [
        dict(file="prior.md", line=1, date="2024-04-28", heading="", text="Kayaking", score=1),
        dict(file="older.md", line=1, date="2024-03-01", heading="", text="Kayaking", score=1),
        dict(file="later.md", line=1, date="2024-05-03", heading="", text="Kayaking", score=1),
    ]
    ranked = memory.merge(hits, hits, "Where did I kayak last week?", as_of=date(2024, 5, 1))
    assert [group[0]["file"] for group in ranked] == ["prior.md", "later.md", "older.md"]


def test_numeric_receipts_reproduce_recall_without_question_text(tmp_path):
    row = dict(question_id="case", question="Where did I visit?", question_type="single",
               question_date="2024/10/01", answer_session_ids=["a"], haystack_session_ids=["a"],
               haystack_dates=["2024/09/01"], haystack_sessions=[[dict(role="user", content="visit Rome")]])
    result = benchmark.evaluate("longmemeval-s", [row], {"bm25": benchmark.CONFIGS["bm25"]}, {}, tmp_path)
    raw = (tmp_path / "longmemeval-s-bm25.jsonl").read_text()
    assert "Rome" not in raw and row["question"] not in raw
    assert json.loads(raw)["session"] == result["bm25"]["groups"]["overall"]["session"]


def test_documents_name_only_configurations_that_exist():
    import re

    root = Path(benchmark.__file__).resolve().parents[1]
    for name in ("MEMORY-RESULTS.md", "SPLITS.md", "bench/dolphin/README.md", "bench/dolphin/RESULTS.md"):
        for command in re.findall(r"(?:[^\n]*\\\n)*[^\n]*--config [^\n]*", (root / name).read_text(encoding="utf-8")):
            if "$BEFORE" not in command:  # a checkout of the release that still had the old profiles
                assert set(re.findall(r"--config ([\w-]+)", command)) <= set(benchmark.CONFIGS), command


def test_scripts_use_only_what_the_benchmark_has():
    import re

    for script in ("retrieval.py", "beam.py"):
        text = (Path(benchmark.__file__).parent / "dolphin" / script).read_text(encoding="utf-8")
        for path in set(re.findall(r"\bbench\.([\w.]+)", text)):
            value = benchmark
            for part in path.split("."):
                value = getattr(value, part)


def test_reranker_is_never_downloaded_by_a_search(monkeypatch):
    import types

    from brain_cli.settings import BrainError

    monkeypatch.setitem(sys.modules, "fastembed.rerank.cross_encoder", types.SimpleNamespace(TextCrossEncoder=None))
    monkeypatch.setitem(sys.modules, "fastembed", types.ModuleType("fastembed"))
    monkeypatch.setitem(sys.modules, "fastembed.rerank", types.ModuleType("fastembed.rerank"))
    with pytest.raises(BrainError, match="python -m brain_cli.memory"):
        memory.load_reranker()
    monkeypatch.setitem(sys.modules, "fastembed.rerank.cross_encoder", None)
    with pytest.raises(BrainError, match="rerank extra"):
        memory.load_reranker()
