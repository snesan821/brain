"""Exercise fallback through the built Rust CLI and a shared SQLite index."""

import json
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

from brain_cli import store
from brain_cli.settings import Settings

RUST = Path(__file__).resolve().parents[1] / "rust" / "target" / "debug" / "brain"
HINT = "brain: run brain index to rebuild the fast index\n"


@pytest.fixture
def rust_index(tmp_path):
    if not RUST.is_file():
        pytest.skip("build the Rust CLI with cargo test to exercise shared-index fallback")
    corpus = tmp_path / "notes"
    corpus.mkdir()
    note = corpus / "garden.md"
    note.write_text("Tomatoes grow in the greenhouse.\n", encoding="utf-8")
    return note, Settings(corpus, tmp_path / "notes.sqlite3")


def run_rust(settings, *command):
    return subprocess.run(
        [RUST, "--corpus", settings.corpus, "--db", settings.database, "--json", *command],
        cwd=settings.corpus.parent, check=True, capture_output=True, text=True,
    )


def snapshot_path(settings):
    with sqlite3.connect(settings.database) as db:
        name, = db.execute("SELECT value FROM meta WHERE key = 'fast_snapshot'").fetchone()
    return settings.database.with_name(name)


@pytest.mark.parametrize("unavailable", ["absent", "deleted", "incomplete", "renamed", "replaced", "updated"])
def test_find_falls_back_to_fts5(rust_index, unavailable):
    note, settings = rust_index
    query = "tomato"
    if unavailable == "absent":
        store.index(settings)
    else:
        run_rust(settings, "index")
        assert json.loads(run_rust(settings, "find", query).stdout)["mode"] == "embedded-bm25"
        if unavailable == "deleted":
            shutil.rmtree(snapshot_path(settings))
        elif unavailable == "incomplete":
            next(snapshot_path(settings).glob("*.fast")).unlink()
        elif unavailable in {"renamed", "replaced"}:
            moved = settings.database.rename(settings.database.with_name("moved.sqlite3"))
            if unavailable == "renamed":
                settings = Settings(settings.corpus, moved)
            else:
                store.index(settings)
        else:
            note.write_text("Peppers grow in the greenhouse.\n", encoding="utf-8")
            store.index(settings)
            query = "pepper"

    result = run_rust(settings, "find", query)
    explicit = run_rust(settings, "find", "--legacy-fts5", query)
    payload = json.loads(result.stdout)
    assert result.stderr == HINT
    assert explicit.stderr == ""
    assert result.stdout == explicit.stdout
    assert payload["mode"] == "fts5"
    assert [hit["cite"] for hit in payload["hits"]] == ["garden.md:1"]
    run_rust(settings, "index")
    recovered = run_rust(settings, "find", query)
    assert recovered.stderr == ""
    assert json.loads(recovered.stdout)["mode"] == "embedded-bm25"


def test_pruned_bm25_flag_matches_scored_search(rust_index):
    _, settings = rust_index
    run_rust(settings, "index", "--scored-bm25")
    query = "tomatoes greenhouse"
    plain = run_rust(settings, "find", "--scored-bm25", query)
    pruned = run_rust(settings, "find", "--prune-bm25", query)
    assert pruned.stdout == plain.stdout
    assert len(json.loads(pruned.stdout)["hits"]) == 1


@pytest.mark.parametrize("writer", ["python", "rust"])
def test_index_scrub_removes_the_old_snapshot(rust_index, writer):
    _, settings = rust_index
    run_rust(settings, "index")
    previous = snapshot_path(settings)
    orphan = previous.with_name(previous.name[:-12] + "Killed123456")  # what a run that was killed leaves
    shutil.copytree(previous, orphan)
    other = previous.with_name(".brain-fast-0123456789abcdef-Another12345")  # of another index in the folder
    other.mkdir()
    with sqlite3.connect(settings.database) as db:
        db.execute("DELETE FROM meta WHERE key = 'redaction'")
    with pytest.raises(subprocess.CalledProcessError) as refused:
        run_rust(settings, "find", "tomato")
    assert refused.value.stderr == f"brain: {store.OUTDATED}\n"
    if writer == "python":
        store.index(settings)
    else:
        run_rust(settings, "index", "--legacy-fts5")
    assert not previous.exists() and not orphan.exists() and other.is_dir()
    assert run_rust(settings, "find", "tomato").stderr == HINT
