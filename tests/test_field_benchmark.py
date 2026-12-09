"""The same ranking and scoring rules apply to every field adapter."""

import math
from pathlib import Path

import pytest


@pytest.fixture
def field(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "bench"))
    import field as benchmark

    return benchmark


def test_quora_rankings_drop_self_and_duplicate_ids_before_cutoff(field):
    query = {"id": "1", "rel": {"2": 1, "3": 1}}
    ranking = field.normalize([1, "2", 2, 9, 3], query, 3, True)
    assert ranking == ["2", "9", "3"]
    assert field.quality([ranking], [query]) == pytest.approx(
        ((1 + 1 / math.log2(4)) / (1 + 1 / math.log2(3)), 1)
    )


def test_non_quora_query_id_is_not_a_passage_self_match(field):
    query = {"id": "1", "rel": {"1": 3, "2": 1}}
    ranking = field.normalize([1, 2], query, 10, False)
    assert field.quality([ranking], [query]) == (1, 1)
    assert field.quality([list(reversed(ranking))], [query])[0] < 1
