"""Test scoring units and the boundary between history and answer labels."""

import sqlite3
import sys
from pathlib import Path
from datetime import date

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
import memory as benchmark
from brain_cli import memory, search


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
