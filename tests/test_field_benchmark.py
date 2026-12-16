"""The same ranking and scoring rules apply to every field adapter."""

import math
import shutil
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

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
    discount = math.log2(3)
    assert field.quality([list(reversed(ranking))], [query])[0] == pytest.approx(
        (1 + 3 / discount) / (3 + 1 / discount)
    )


def test_exact_check_rejects_rank_changes_even_at_the_same_ndcg(field):
    from check_exact import compare

    queries = [{"id": "1", "rel": {"2": 1}}]

    def run(rankings):
        return {"dataset": "BEIR Quora", "split": "test",
                "result": [{"k": 10, "rankings": [rankings]}]}

    assert compare(run([1, 2, 3, 4]), run([2, 3, 4]), queries, "brain")["identical"] == 1
    with pytest.raises(ValueError, match="1 ranking changes, NDCG@10 1.000000 -> 1.000000"):
        compare(run([1, 2, 3, 4]), run([2, 4, 3]), queries, "brain")


def test_exact_check_rejects_agreement_with_the_wrong_reference(field):
    from check_exact import compare, verify_run

    queries = [{"id": "1", "rel": {"2": 1}}]

    def run(rankings):
        return {"dataset": "BEIR Quora", "split": "test",
                "result": [{"k": 10, "rankings": [rankings]}]}

    reference = run([2, 3, 4])
    ledger = {"brain": compare(reference, reference, queries, "brain")}
    assert compare(reference, reference, queries, "brain", expected=ledger) == ledger["brain"]
    assert verify_run(reference, queries, "brain", ledger) == ledger["brain"]
    wrong = run([2, 4, 3])
    with pytest.raises(ValueError, match="committed Quora fingerprint"):
        verify_run(wrong, queries, "brain", ledger)
    with pytest.raises(ValueError, match="results differ from the committed Quora fingerprint"):
        compare(wrong, wrong, queries, "brain", expected=ledger)


def test_full_msmarco_corpus_streams_from_the_archive(tmp_path, field):
    if shutil.which("unzip") is None:
        pytest.skip("unzip is required for full MS MARCO runs")
    archive = tmp_path / "msmarco.zip"
    document = b'{"_id":"1","text":"a passage"}\n'
    with ZipFile(archive, "w") as output:
        output.writestr("msmarco/corpus.jsonl", document)
    args = SimpleNamespace(msmarco=archive, passages=field.MSMARCO_FULL)
    extracted = tmp_path / "corpus.jsonl"
    with field.corpus_input(args, extracted) as (filename, stream):
        assert filename == "/dev/stdin"
        assert stream.read() == document
    assert not extracted.exists()


def test_shared_host_keeps_load_telemetry(field, monkeypatch, tmp_path):
    sensor = tmp_path / "temperature"
    sensor.write_text("98500")
    monkeypatch.setattr(field.os, "getloadavg", lambda: (9.0, 10.0, 8.0))
    monkeypatch.delenv("BRAIN_BENCH_SHARED_HOST", raising=False)
    with pytest.raises(RuntimeError, match="five-minute load"):
        field.observe(sensor)
    monkeypatch.setenv("BRAIN_BENCH_SHARED_HOST", "1")
    field.wait_for_load()
    assert field.observe(sensor) == {"load": (9.0, 10.0, 8.0), "temp_c": 98.5}


def test_quora_pairs_respect_four_cpu_taskset(field, monkeypatch):
    import quora_pairs

    calls = []
    monkeypatch.setattr(field.os, "sched_setaffinity", lambda pid, cpus: calls.append((pid, cpus)), raising=False)
    monkeypatch.setattr(field.os, "sched_getaffinity", lambda pid: {3, 4, 11, 12}, raising=False)
    quora_pairs.pin_cpus()
    assert calls == []
    monkeypatch.setattr(field.os, "sched_getaffinity", lambda pid: set(range(16)))
    quora_pairs.pin_cpus()
    assert calls == [(0, {5, 6, 13, 14})]


def test_scored_replay_pairs_check_load_before_each_pass(field, monkeypatch, tmp_path):
    import scored_ab

    commands = {"old": ("control", []), "new": ("candidate", ["--simd-scores"])}
    queries, hits = [{"id": "1"}], [[[7, 1065353216]]]
    calls = []

    def replay(binary, index, texts, depth, *flags):
        calls.append((binary, flags))
        assert depth == 11
        return {"hits": hits, "pass": {"before": [1, 2, 3], "after": [1, 2, 3],
                                       "milliseconds": [float(len(calls))]}}

    monkeypatch.setattr(scored_ab.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(scored_ab, "replay", replay)
    load = iter(["1 7.9 3", "1 8 3"])
    monkeypatch.setattr(Path, "read_text", lambda self: next(load))
    with pytest.raises(RuntimeError, match="five-minute load"):
        scored_ab.timed_pairs(commands, tmp_path, tmp_path, queries, hits)
    assert calls == [("control", ("--timing",))]

    calls.clear()
    monkeypatch.setattr(Path, "read_text", lambda self: "1 2 3")
    result = scored_ab.timed_pairs(commands, tmp_path, tmp_path, queries, hits)
    a, b = ("control", ("--timing",)), ("candidate", ("--simd-scores", "--timing"))
    assert calls == [a, b, b, a, a, b, b, a, a, b]
    assert result["median"] == {"old": {"p50_ms": 5, "p99_ms": 5},
                                "new": {"p50_ms": 6, "p99_ms": 6}}
    with pytest.raises(ValueError, match="score bits differ for query 1"):
        scored_ab.require_equal(hits, [[[7, 1065353217]]], queries, 11)
