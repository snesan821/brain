import json
import os
import sqlite3
import stat
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

fixture, parametrize, skipif = pytest.fixture, pytest.mark.parametrize, pytest.mark.skipif
ROOT = Path(__file__).resolve().parents[1]
FIELDS = {
    "index": {"added", "updated", "removed", "unchanged", "skipped", "skipped_folders", "notes", "chunks"},
    "find": {"query", "mode", "hits"},
    "ask": {"query", "hits", "latest"},
    "why": {"query", "hits"},
    "recent": {"query", "since", "through", "hits"},
    "stats": {"notes", "chunks", "decisions", "links", "newest_note", "indexed_at", "embeddings"},
    "embed": {"model", "embedded", "pending", "added"},
}
HIT_FIELDS = {"file", "line", "end", "heading", "date", "decision", "text", "cite", "score"}


@fixture
def cli(tmp_path):
    def run(*args, code=0, env=None, warnings=None):
        child_env = {key: value for key, value in os.environ.items() if not key.startswith("BRAIN_")}
        child_env["PYTHONPATH"] = str(ROOT / "src")
        child_env["XDG_DATA_HOME"] = str(tmp_path / "data")
        child_env["XDG_CACHE_HOME"] = str(tmp_path / "cache")
        child_env.update(env or {})
        process = subprocess.run([sys.executable, "-m", "brain_cli", *args], cwd=tmp_path,
                                 capture_output=True, text=True, encoding="utf-8", env=child_env)
        assert process.returncode == code, process.stderr
        if code or "--json" not in args:
            return process
        if warnings is None:
            assert process.stderr == ""
        else:
            warnings.append(process.stderr)
        payload = json.loads(process.stdout)
        command = next(name for name in args if name in FIELDS)
        assert set(payload) == FIELDS[command] | {"schema_version", "command"}
        assert payload["schema_version"] == 1 and payload["command"] == command
        return payload

    return run


def write(directory, filename, text):
    path = directory / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def assert_hit(hit, corpus):
    assert set(hit) == HIT_FIELDS
    assert type(hit["decision"]) is bool
    assert isinstance(hit["heading"], str)
    assert hit["date"] is None or date.fromisoformat(hit["date"])
    assert hit["score"] is None or isinstance(hit["score"], float)
    assert not Path(hit["file"]).is_absolute()
    assert ".." not in Path(hit["file"]).parts
    assert hit["cite"] == f"{hit['file']}:{hit['line']}"
    lines = (corpus / hit["file"]).read_text(encoding="utf-8").splitlines()
    assert 1 <= hit["line"] <= hit["end"] <= len(lines)
    assert hit["text"] == "\n".join(lines[hit["line"] - 1:hit["end"]])


def test_sample_index_and_cli_json(cli):
    corpus = ROOT / "examples" / "notes"
    options = ("--corpus", str(corpus), "--json")
    indexed = cli(*options, "index")
    assert indexed["notes"] == indexed["added"] == 30
    assert indexed["chunks"] == 180
    stats = cli("stats", *options)
    assert stats["notes"] == 30
    assert stats["decisions"] == stats["links"] == 30
    assert stats["embeddings"]["embedded"] == 0
    assert stats["embeddings"]["pending"] == stats["chunks"]
    assert stats["newest_note"] == "2026-11-09"
    assert stats["indexed_at"].endswith("+00:00")

    for command in ("find", "ask", "why", "recent"):
        options_for_command = (*options, "--days", "3650") if command == "recent" else options
        results = cli(command, "greenhouse irrigation", *options_for_command)
        assert results["query"] == "greenhouse irrigation"
        assert results["hits"]
        for hit in results["hits"]:
            assert_hit(hit, corpus)
        if command == "ask":
            assert results["latest"] in results["hits"]
            assert results["latest"]["date"] == max(hit["date"] for hit in results["hits"] if hit["date"])


def test_find_skips_imports_that_only_other_commands_need(cli, tmp_path):
    # Startup is most of a search's time. Config files, indexing, remember and setup need these.
    write(tmp_path / "notes", "a.md", "# Kiln\n\nFiring notes.\n")
    cli("--corpus", "notes", "index", "--json")
    lazy = ["brain_cli.markdown", "brain_cli.notefiles", "subprocess", "tomllib"]
    code = ("import sys\nfrom brain_cli.cli import main\n"
            "main(['--corpus', 'notes', 'find', 'kiln', '--json'])\n"
            "print(sorted(set(sys.argv[1:]) & set(sys.modules)))")
    env = {key: value for key, value in os.environ.items() if not key.startswith("BRAIN_")}
    env.update(PYTHONPATH=str(ROOT / "src"), XDG_DATA_HOME=str(tmp_path / "data"),
               XDG_CONFIG_HOME=str(tmp_path / "config"))
    process = subprocess.run([sys.executable, "-c", code, *lazy], cwd=tmp_path, capture_output=True, text=True,
                             encoding="utf-8", env=env)
    assert process.returncode == 0, process.stderr
    found, modules = process.stdout.splitlines()
    assert json.loads(found)["hits"] and modules == "[]"


def test_bm25_and_porter_stemming(cli, tmp_path):
    corpus = tmp_path / "notes"
    write(corpus, "nested/strong.MARKDOWN", "# Tests\n\nCooling fans cool a cabinet. Cooling prevents heat.\n")
    write(corpus, "weak.md", "A cool box with unrelated supplies.\n")
    write(corpus, "none.md", "An unrelated container holding iron and wood.\n")
    cli("index")
    found = cli("find", "--json", '"COOLING" NOT ()')
    assert [hit["file"] for hit in found["hits"]] == ["nested/strong.MARKDOWN", "weak.md"]
    assert found["hits"][0]["score"] > found["hits"][1]["score"] > 0
    assert cli("find", "!!!", "--json")["hits"] == []
    assert cli("find", "cool", "-n", "1", "--json")["hits"] == found["hits"][:1]


@parametrize("stdout_encoding", ["ascii", "utf-16"])
def test_json_preserves_unicode_across_stdout_encodings(cli, tmp_path, stdout_encoding):
    corpus = tmp_path / "notes"
    write(corpus, "weekly/café.md", "A résumé from the café.\n")
    cli("index")
    found = cli("find", "resume", "--json", env={"PYTHONIOENCODING": stdout_encoding})
    hit = found["hits"][0]
    assert hit["cite"] == "weekly/café.md:1"
    assert_hit(hit, corpus)


def test_incremental_add_edit_delete_and_noop(cli, tmp_path):
    corpus = tmp_path / "notes"
    path = write(corpus, "mutable.md", "alpha\n")
    removed = write(corpus, "obsolete.md", "legacy\n")
    write(corpus, "stable.md", "unmodified\n")
    first = cli("index", "--json")
    assert (first["added"], first["updated"], first["removed"], first["unchanged"]) == (3, 0, 0, 0)
    db = next((tmp_path / "data" / "brain").glob("*.sqlite3"))
    state = db.read_bytes()
    stamp = db.stat().st_mtime_ns
    second = cli("index", "--json")
    assert (second["added"], second["updated"], second["removed"], second["unchanged"]) == (0, 0, 0, 3)
    assert db.stat().st_mtime_ns == stamp
    assert db.read_bytes() == state

    before = path.stat()
    write(corpus, "mutable.md", "bravo\n")
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    removed.unlink()
    write(corpus, "added.md", "delta\n")
    third = cli("index", "--json")
    assert (third["added"], third["updated"], third["removed"], third["unchanged"]) == (1, 1, 1, 1)
    assert third["notes"] == 3
    for word in ("alpha", "legacy"):
        assert cli("find", word, "--json")["hits"] == []
    for word in ("bravo", "delta", "unmodified"):
        assert len(cli("find", word, "--json")["hits"]) == 1


def test_ask_why_and_recent(cli, tmp_path):
    corpus = tmp_path / "notes"
    today = date.today()
    old, new, future = today - timedelta(days=6), today - timedelta(days=2), today + timedelta(days=1)
    write(corpus, f"{old}-timer.md", "Decision: install a timer for irrigation because it is simple.\n")
    write(corpus, "status/weekly.md",
          f"# Work log\n\n## {new}\n\nThe irrigation timer stopped.\n\n## Separate topic\n\nUndated irrigation.\n")
    write(corpus, f"{future}-future.md", "A status update about a shovel.\n")
    write(corpus, f"{new}-storage.md", "A status update about a shovel.\n")
    cli("index")
    ask = cli("ask", "irrigation", "--json")
    assert ask["latest"]["date"] == new.isoformat()
    why = cli("why", "irrigation", "-n", "1", "--json")
    assert why["hits"][0]["decision"]
    assert why["hits"][0]["file"] == f"{old}-timer.md"
    recent = cli("recent", "irrigation", "--days", "6", "--json")
    assert recent["through"] == today.isoformat() and recent["since"] == old.isoformat()
    assert [hit["date"] for hit in recent["hits"]] == [new.isoformat(), old.isoformat()]
    assert all(hit["score"] is None for hit in recent["hits"])
    recent = cli("recent", "--days", "2", "--json")
    assert recent["query"] is None
    assert {hit["file"] for hit in recent["hits"]} == {"status/weekly.md", f"{new}-storage.md"}
    assert cli("recent", "--days", "0", "--json")["hits"] == []


def test_path_settings_and_precedence(cli, tmp_path):
    write(tmp_path, "config/custom.toml", '[brain]\ncorpus = "../configured"\ndatabase = "index with space.sqlite3"\n')
    write(tmp_path, "configured/one.md", "configuredword\n")
    write(tmp_path, "environment/one.md", "environmentword\n")
    write(tmp_path, "flags/one.md", "flagword\n")
    choice = ("--config", "config/custom.toml")
    cli("index", *choice)
    assert (tmp_path / "config" / "index with space.sqlite3").is_file()
    assert cli("find", "configuredword", *choice, "--json")["hits"]
    env = {"BRAIN_CONFIG": "config/custom.toml", "BRAIN_CORPUS": "environment", "BRAIN_DB": "env.sqlite3"}
    cli("index", env=env)
    assert cli("find", "environmentword", "--json", env=env)["hits"]
    cli("--corpus", "flags", "index", "--db", "flags.sqlite3", env=env)
    assert cli("find", "flagword", "--corpus", "flags", "--db", "flags.sqlite3", "--json", env=env)["hits"]
    assert "different corpus" in cli("index", "--corpus", "environment", *choice, code=1).stderr


def test_config_discovery_and_errors(cli, tmp_path):
    write(tmp_path, ".brain.toml", '[brain]\ncorpus = "hidden-config"\n')
    write(tmp_path, "hidden-config/one.md", "notes\n")
    assert cli("index", "--json")["notes"] == 1
    write(tmp_path, "brain.toml", '[brain]\ncorpus = "visible-config"\n')
    write(tmp_path, "visible-config/one.md", "notes\n")
    assert "run brain index" in cli("stats", code=1).stderr
    assert cli("index", "--json")["notes"] == 1
    assert cli("find", "notes", "--limit", "0", code=2).stdout == ""
    assert cli("recent", "--days", "-1", code=2).stdout == ""
    assert "unembedded passages" in cli("find", "notes", "--hybrid", code=1).stderr


def test_empty_corpus_and_symlink_exclusion(cli, tmp_path):
    corpus = tmp_path / "notes"
    corpus.mkdir()
    outside = write(tmp_path, "other/outside.md", "outside\n")
    (corpus / "linked.md").symlink_to(outside)
    (corpus / "elsewhere").symlink_to(outside.parent, target_is_directory=True)
    write(corpus, ".git/metadata.md", "unrelated\n")
    assert cli("index", "--json")["notes"] == 0
    assert cli("find", "outside", "--json")["hits"] == []
    assert cli("find", "outside", "--hybrid", "--json")["hits"] == []
    assert cli("embed", "--json")["added"] == 0
    assert cli("stats", "--json")["newest_note"] is None


def test_fenced_markdown_preserves_lines_without_extracting_metadata(cli, tmp_path):
    corpus = tmp_path / "notes"
    write(corpus, "example.md",
          "# C# example\n\n[Guide](guide.md)\n\n~~~markdown\n"
          "# 2026-10-01\nDecision: literal example\n[[literal-link]]\n")
    cli("index")
    stats = cli("stats", "--json")
    assert stats["decisions"] == 0 and stats["links"] == 1 and stats["newest_note"] is None
    hit = cli("find", "literal", "--json")["hits"][0]
    assert hit["heading"] == "C# example" and hit["end"] == 8
    assert_hit(hit, corpus)


def test_preserves_unrelated_sqlite_database(cli, tmp_path):
    (tmp_path / "notes").mkdir()
    path = tmp_path / "existing.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE unrelated (value TEXT)")
    assert "already contains tables" in cli("index", "--db", str(path), code=1).stderr
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT name FROM sqlite_schema").fetchall() == [("unrelated",)]

def test_index_lives_in_a_private_per_user_folder(cli, tmp_path):
    write(tmp_path / "one", "a.md", "alpha\n")
    write(tmp_path / "two", "a.md", "alpha\n")
    cli("index", "--corpus", "one")
    cli("index", "--corpus", "two")
    folder = tmp_path / "data" / "brain"
    files = sorted(folder.glob("index-*.sqlite3"))
    assert len(files) == 2
    assert not (tmp_path / ".brain").exists()
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    for file in files:
        assert stat.S_IMODE(file.stat().st_mode) == 0o600
    assert cli("find", "alpha", "--corpus", "one", "--json")["hits"]
    # Commands work from any working directory when the corpus path is absolute.
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    process = subprocess.run(
        [sys.executable, "-m", "brain_cli", "find", "alpha", "--json", "--corpus", str(tmp_path / "one")],
        cwd=elsewhere, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(ROOT / "src"),
                                                            "XDG_DATA_HOME": str(tmp_path / "data")})
    assert process.returncode == 0, process.stderr
    assert json.loads(process.stdout)["hits"]


def test_index_location_falls_back_to_home_and_honors_db_override(cli, tmp_path):
    write(tmp_path, "notes/a.md", "alpha\n")
    home = tmp_path / "home"
    home.mkdir()
    env = {"HOME": str(home), "XDG_DATA_HOME": "relative-is-ignored"}
    cli("index", "--json", env=env)
    assert len(list((home / ".local" / "share" / "brain").glob("index-*.sqlite3"))) == 1
    custom = tmp_path / "custom" / "mine.sqlite3"
    cli("index", "--db", str(custom))
    assert custom.is_file()
    assert cli("find", "alpha", "--db", str(custom), "--json")["hits"]


def test_non_utf8_filenames_are_skipped_with_a_warning(cli, tmp_path):
    corpus = tmp_path / "notes"
    write(corpus, "good.md", "alpha\n")
    try:
        (corpus / os.fsdecode(b"bad-\xff.md")).write_text("beta\n", encoding="utf-8")
        (corpus / os.fsdecode(b"dir-\xfe")).mkdir()
        (corpus / os.fsdecode(b"dir-\xfe") / "inner.md").write_text("gamma\n", encoding="utf-8")
    except OSError:
        pytest.skip("filesystem rejects non-UTF-8 names")
    warnings = []
    indexed = cli("index", "--json", warnings=warnings)
    assert (indexed["notes"], indexed["skipped"]) == (1, 1)
    assert warnings[0].count("non-UTF-8") == 2
    assert not cli("find", "beta", "--json")["hits"]


@skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), reason="needs permission checks")
def test_unreadable_note_is_skipped_with_a_warning(cli, tmp_path):
    corpus = tmp_path / "notes"
    write(corpus, "good.md", "alpha\n")
    secret = write(corpus, "locked.md", "beta\n")
    cli("index", "--json")
    secret.write_text("beta edited\n", encoding="utf-8")
    secret.chmod(0)
    try:
        warnings = []
        payload = cli("index", "--json", warnings=warnings)
    finally:
        secret.chmod(0o600)
    assert (payload["notes"], payload["removed"], payload["skipped"]) == (1, 1, 1)
    assert "skipping unreadable note 'locked.md'" in warnings[0]
    assert not cli("find", "beta", "--json")["hits"]