"""Compare the Rust binary to the Python CLI from the same checkout."""

import json
import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "benchmarks"))
from bench import generate_notes

QUERIES = (
    "greenhouse irrigation", "kiln ventilation", "map archive", "waterwheel bearings",
    "trail drainage", "orchard pruning", "wind tunnel", "paper casting", "rain gauge",
    "seed inventory", "greenhouses", "ventilating", "BEARINGS bearings Bearings",
    "watering schedule", "ceramic glaze", "flow rate", "seed tray", "trail culvert",
    "archival scans", "inspection checklist", "waterwheel paddles", "repeat calibration",
    "synthetic trial", "recorded baseline", "sample 42", "2026-10-19", "note-00420",
    "batch-03", "greenhouse_kiln", "wind-tunnel", "\"rain gauge\"", "seed OR inventory",
    "heading:trial + baseline*", "(map AND archive) NOT fold", "-trail", "cafe\u0301 naïve",
    "🧪", "* + \" : _", "", "zzunmatchedtoken",
)


def clean_environment():
    return {
        key: value for key, value in os.environ.items()
        if not key.startswith("BRAIN_") and key != "PYTHONPATH"
    }


class Harness:
    def __init__(self, rust, workspace):
        self.workspace = workspace
        self.commands = {"Rust": [str(rust)], "Python": [sys.executable, "-m", "brain_cli"]}
        self.env = {
            **clean_environment(),
            "PYTHONPATH": str(ROOT / "src"),
            "XDG_DATA_HOME": str(workspace / "data"),
        }

    def invoke(self, language, *args, code=0, env=None, cwd=None):
        output = subprocess.run(
            [*self.commands[language], *map(str, args)], cwd=cwd or self.workspace,
            env={**self.env, **(env or {})}, capture_output=True, timeout=120,
        )
        assert output.returncode == code, (language, args, output.returncode, output.stderr)
        return output

    def payload(self, language, *args, **options):
        return json.loads(self.invoke(language, "--json", *args, **options).stdout)

    def equal(self, *args, env=None):
        if "find" in args:
            position = args.index("find") + 1
            args = (*args[:position], "--legacy-fts5", *args[position:])
        expected = self.payload("Python", *args, env=env)
        actual = self.payload("Rust", *args, env=env)
        assert expected == actual, (args, expected, actual)
        return actual


def golden(harness, name, corpus, notes, chunks):
    python_db = harness.workspace / f"{name}-python.sqlite3"
    rust_db = harness.workspace / f"{name}-rust.sqlite3"
    python_args = ("--corpus", corpus, "--db", python_db)
    rust_args = ("--corpus", corpus, "--db", rust_db)
    indexed = harness.payload("Python", *python_args, "index")
    assert (indexed["notes"], indexed["chunks"]) == (notes, chunks)
    assert harness.payload("Rust", *rust_args, "index") == indexed
    missing = harness.invoke("Rust", *rust_args, "find", "--scored-bm25", "seedlings", code=1)
    assert b"run brain index --scored-bm25" in missing.stderr
    assert harness.payload("Rust", *rust_args, "index", "--scored-bm25")["unchanged"] == notes
    for query in QUERIES:
        args = ("find", "--legacy-fts5", "--", query)
        expected = harness.payload("Python", *python_args, *args)
        # Full deltas include scores, metadata, citation, line range, and the original query.
        actual = harness.payload("Rust", *rust_args, *args)
        assert expected == actual, (name, query, expected, actual)
        default = harness.payload("Rust", *rust_args, "find", "--", query)
        explicit = harness.payload("Rust", *rust_args, "find", "--fast", "--", query)
        assert default == explicit, (name, query, default, explicit)
        scored = harness.payload("Rust", *rust_args, "find", "--scored-bm25", "--", query)
        assert scored == default, (name, query, scored, default)
        if name == "demo":
            assert harness.payload("Rust", "demo", "--", query) == {**expected, "command": "demo"}
    for query in ("greenhouse irrigation", "🔥"):
        args = ("find", "--legacy-fts5", "--", query)
        assert (harness.invoke("Python", *python_args, *args).stdout
                == harness.invoke("Rust", *rust_args, *args).stdout)
    assert len(QUERIES) == len(set(QUERIES)) == 40
    print(f"{name}: {len(QUERIES)}/{len(QUERIES)} default, scored, explicit fast, and Rust/Python FTS5 JSON")


def interoperability(harness):
    workspace = harness.workspace
    corpus = workspace / "notes"
    corpus.mkdir()
    old = corpus / "2026-10-06-unicode.md"
    old.write_bytes(
        "\ufeff# Café 👋 2026-10-05 ###\r\n\r\n"
        "- **We agreed** on naïve seedlings with [guide](guide.md) and [[label|short]].\r"
        "\r~~~md\r\n# Literal 2026-10-04\r\nDecision: [[fenced]]\r\n~~~\r\n"
        "\r\nUndated prose 12026-09-30 and 2026-04-31.\r\n".encode() + b"replacement \xff\n"
    )
    repeated = corpus / "repeated.MARKDOWN"
    repeated.write_text("seedlings seedlings\n", encoding="utf-8")
    nested = corpus / "nested"
    nested.mkdir()
    (nested / "one.md").write_text(
        "Seedlings grow.\n\n# Long passage\n\n"
        + "é" * 1601 + "\nAfter the long line.\n\n"
        + "\n".join(f"lineword {number}" for number in range(18)) + "\n",
        encoding="utf-8",
    )
    if os.name == "posix":
        (corpus / "alias.md").symlink_to(repeated)
        (corpus / "nested-alias").symlink_to(nested, target_is_directory=True)
        (corpus / ".git").mkdir()
        (corpus / ".git" / "ignore.md").write_text("unlisted\n", encoding="utf-8")
        bad = os.fsencode(corpus) + b"/bad-\xff.md"
        with open(bad, "wb") as note:
            note.write(b"unlisted\n")
    commands = (
        ("find", "Cafe\u0301"),
        ("find", "NAÏVE seedlings"),
        ("find", "replacement"),
        ("find", "literal 2026-10-04"),
        ("find", "lineword"),
        ("find", "after"),
        ("find", "guide", "--limit=1"),
        ("find", "seedlings", "-n", "2", "-n", "١"),
        ("find", "-42"),
        ("find", "unlisted"),
        ("find", "* + \" : _"),
        ("find", ""),
        ("ask", "seedlings"),
        ("why", "seedlings"),
        ("recent", "--days", "9999999999999999999999"),
        ("recent", "seedlings", "--days=3_650"),
        ("recent", "--days", "-0"),
        ("stats",),
    )
    data = Path(harness.env["XDG_DATA_HOME"])
    from_python = {}
    for writer, other in (("Python", "Rust"), ("Rust", "Python")):
        env = {"XDG_DATA_HOME": str(data / writer)}
        assert harness.payload(writer, "index", env=env)["notes"] == 3
        folder = Path(env["XDG_DATA_HOME"]) / "brain"
        databases = list(folder.glob("index-*.sqlite3"))
        assert len(databases) == 1
        db = databases[0]
        if os.name == "posix":
            assert stat.S_IMODE(folder.stat().st_mode) == 0o700
            assert stat.S_IMODE(db.stat().st_mode) == 0o600
        for command in commands:
            payload = harness.equal(*command, env=env)
            payload.pop("indexed_at", None)
            if writer == "Python":
                from_python[command] = payload
            else:
                assert payload == from_python[command], (command, payload, from_python[command])
        assert harness.payload(other, "index", env=env)["unchanged"] == 3
        assert list(folder.glob("index-*.sqlite3")) == [db]

    env = {"XDG_DATA_HOME": str(data / "Python")}
    db = next((Path(env["XDG_DATA_HOME"]) / "brain").glob("index-*.sqlite3"))
    with sqlite3.connect(db) as connection:
        connection.execute(
            "INSERT INTO vectors SELECT id, 'BAAI/bge-small-en-v1.5', x'00000000' FROM chunks"
        )
    assert harness.payload("Rust", "index", env=env)["unchanged"] == 3
    assert harness.equal("stats", env=env)["embeddings"]["pending"] == 0
    old.write_text("Edited text with fig and seedlings.\n", encoding="utf-8")
    repeated.unlink()
    indexed = harness.payload("Rust", "index", env=env)
    assert indexed == {
        "schema_version": 1, "command": "index", "added": 0, "updated": 1,
        "removed": 1, "unchanged": 1, "notes": 2, "chunks": 7,
    }, indexed
    assert harness.equal("stats", env=env)["embeddings"]["embedded"] == 6
    assert harness.equal("find", "fig", env=env)["hits"][0]["line"] == 1
    assert harness.equal("find", "Cafe\u0301", env=env)["hits"] == []
    assert harness.payload("Python", "index", env=env)["unchanged"] == 2
    print("Cross-implementation indexes, Unicode, updates, vectors, and permissions passed")


def cli_contract(harness):
    workspace = harness.workspace
    config_dir = workspace / "config"
    config_dir.mkdir()
    config = config_dir / "custom.toml"
    config.write_text('[brain]\ncorpus = "../notes"\ndatabase = "index with space.sqlite3"\n',
                      encoding="utf-8")
    assert harness.payload("Rust", "--config", config, "index")["notes"] == 2
    assert harness.equal("find", "fig", "--config", config)["hits"]
    env = {"BRAIN_CONFIG": str(config), "BRAIN_DB": "env.sqlite3", "BRAIN_CORPUS": "absent"}
    assert harness.payload("Rust", "--corpus", "absent", "index", "--corpus", "notes",
                           env=env)["notes"] == 2
    assert (workspace / "env.sqlite3").is_file()
    assert harness.equal("--corpus", "notes", "find", "fig", env=env)["hits"]

    errors = (
        (2, ("find", "fig", "--limit", "0"), b""),
        (2, ("find", "fig", "--limit", "1001"), b""),
        (2, ("find",), b""),
        (2, ("recent", "--days=-1"), b""),
        (1, ("find", "fig", "--db", "does-not-exist.sqlite3"), b"index missing"),
        (1, ("find", "fig", "--hybrid"), b"Python-only"),
        (1, ("embed",), b"Python-only"),
    )
    for code, args, message in errors:
        output = harness.invoke("Rust", *args, code=code)
        assert not output.stdout and message in output.stderr, (args, output)
    # Index creation must leave an existing unrelated database alone.
    unrelated = workspace / "unrelated.sqlite3"
    with sqlite3.connect(unrelated) as connection:
        connection.execute("CREATE TABLE unrelated (value TEXT)")
    failed = harness.invoke("Rust", "index", "--db", unrelated, code=1)
    assert b"already contains tables" in failed.stderr
    with sqlite3.connect(unrelated) as connection:
        assert connection.execute("SELECT name FROM sqlite_schema").fetchall() == [("unrelated",)]


def database_path_regression(harness):
    corpus = harness.workspace / "notes"
    corpus.mkdir()
    for database in ("/", ".", str(harness.workspace) + os.sep):
        for language in ("Rust", "Python"):
            failed = harness.invoke(language, "index", "--corpus", corpus, "--db", database, code=1)
            assert b"directory" in failed.stderr.lower() and b"panic" not in failed.stderr.lower()
            assert not failed.stdout


def corpus_identity_regression(harness):
    if os.name != "posix":
        return
    db = harness.workspace / "identity.sqlite3"
    for bad_byte in (b"\xfe", b"\xff"):
        corpus = Path(os.fsdecode(os.fsencode(harness.workspace) + b"/notes-" + bad_byte))
        corpus.mkdir()
        for language in ("Rust", "Python"):
            failed = harness.invoke(language, "index", "--corpus", corpus, "--db", db, code=1)
            assert b"UTF-8" in failed.stderr and not failed.stdout
            assert not db.exists()
    # Ownership checks reject these paths for an existing index, too.
    good = harness.workspace / "valid-utf8-notes"
    good.mkdir()
    harness.payload("Rust", "index", "--corpus", good, "--db", db)
    for language in ("Rust", "Python"):
        failed = harness.invoke(language, "stats", "--corpus", corpus, "--db", db, code=1)
        assert b"UTF-8" in failed.stderr


def database_edge_cases(harness):
    workspace = harness.workspace
    corpus = workspace / "notes"
    corpus.mkdir()
    (corpus / "file.md").write_text("Local content.\n", encoding="utf-8")
    if os.name == "posix":
        nested = corpus / "nested"
        nested.mkdir()
        (nested / "child.md").write_text("Nested content.\n", encoding="utf-8")
        (nested / "alias").symlink_to(nested, target_is_directory=True)
        (nested / "missing.md").symlink_to("missing.txt")
        fifo = workspace / "fifo"
        os.mkfifo(fifo)
        for language in ("Rust", "Python"):
            failed = harness.invoke(language, "index", "--db", fifo, code=1)
            assert b"regular file" in failed.stderr
        expected = 2
    else:
        expected = 1

    for language in ("Rust", "Python"):
        env = {"XDG_DATA_HOME": str(workspace / language)}
        assert harness.payload(language, "index", "--db", "", env=env)["notes"] == expected
        relative = f"{language}.sqlite3"
        assert harness.payload(language, "index", "--db", relative)["notes"] == expected
        assert (workspace / relative).is_file()
        if os.name == "posix":
            alias = workspace / f"{language}-alias"
            target = workspace / f"{language}-new.sqlite3"
            alias.symlink_to(target)
            assert harness.payload(language, "index", "--db", alias)["notes"] == expected
            assert target.is_file()


def legacy_corpus_identity(harness):
    corpus = harness.workspace / "legacy-\ufffd"
    corpus.mkdir()
    for writer in ("Rust", "Python"):
        db = harness.workspace / f"{writer}.sqlite3"
        args = ("--corpus", corpus, "--db", db)
        harness.payload(writer, *args, "index")
        harness.equal(*args, "stats")
        with sqlite3.connect(db) as connection:
            connection.execute("DELETE FROM meta WHERE key = 'corpus_encoding'")
        for reader in ("Rust", "Python"):
            failed = harness.invoke(reader, *args, "stats", code=1)
            assert b"ambiguous legacy corpus path" in failed.stderr


def unicode_regression(harness):
    corpus = harness.workspace / "notes"
    corpus.mkdir()
    (corpus / "unicode.md").write_text(
        "Boundary examples: \u1c88 \u1c89 \u1c8a \U00011f04 \U00010400.\n", encoding="utf-8"
    )
    flags = ("--corpus", corpus)
    assert harness.payload("Python", *flags, "index")["notes"] == 1
    for query, hit_count in (
        ("\u1c89", 0), ("\u1c8a", 0), ("\u1c88", 1),
        ("\U00011f04", 0), ("\U00010400", 1),
    ):
        assert len(harness.equal(*flags, "find", query)["hits"]) == hit_count


def fast_snapshot_regression(harness):
    workspace = harness.workspace
    corpus = workspace / "notes"
    corpus.mkdir()
    note = corpus / "note.md"
    note.write_text("Homegrown tomatoes and peppers.\n", encoding="utf-8")
    database = workspace / "fast.sqlite3"
    flags = ("--corpus", corpus, "--db", database)
    harness.payload("Python", *flags, "index")
    missing = harness.invoke("Rust", *flags, "find", "--fast", "tomato", code=1)
    assert b"fast index missing or stale" in missing.stderr
    assert harness.payload("Rust", *flags, "find", "tomato") == harness.equal(*flags, "find", "tomato")

    assert harness.payload("Rust", *flags, "index")["unchanged"] == 1
    result = harness.payload("Rust", *flags, "find", "--fast", "tomato")
    assert result["mode"] == "bm25" and result["hits"][0]["cite"] == "note.md:1"
    assert harness.payload("Rust", *flags, "find", "tomato") == result
    assert harness.equal(*flags, "find", "tomato") != result
    assert b"--legacy-fts5" in harness.invoke("Rust", "find", "--help").stdout
    with sqlite3.connect(database) as db:
        previous = workspace / db.execute(
            "SELECT value FROM meta WHERE key = 'fast_snapshot'"
        ).fetchone()[0]
    assert previous.stat().st_mode & 0o777 == 0o700

    bad_model = workspace / "invalid-model"
    bad_model.mkdir()
    (bad_model / "tokenizer.json").write_text("{}", encoding="utf-8")
    failed = harness.invoke("Rust", *flags, "embed", "--model-dir", bad_model, code=1)
    assert b"differs from the pinned Potion model" in failed.stderr
    assert harness.payload("Rust", *flags, "find", "--fast", "tomato") == result
    assert [path for path in workspace.glob(".brain-fast-*")] == [previous]

    mapped = list(previous.glob("*.words-v1"))
    assert len(mapped) == 1
    mapped[0].unlink()
    assert harness.payload("Rust", *flags, "find", "tomato") == result
    assert harness.payload("Rust", *flags, "index")["unchanged"] == 1
    assert not previous.exists()
    with sqlite3.connect(database) as db:
        previous = workspace / db.execute(
            "SELECT value FROM meta WHERE key = 'fast_snapshot'"
        ).fetchone()[0]
    assert len(list(previous.glob("*.words-v1"))) == 1

    metadata = previous / "meta.json"
    legacy = json.loads(metadata.read_text(encoding="utf-8"))
    legacy["schema"] = [field for field in legacy["schema"] if field["name"] != "rerank_words"]
    metadata.write_text(json.dumps(legacy), encoding="utf-8")
    # The migration copies the graph as an opaque file. No model files are needed for this check.
    existing_graph = b"existing vector snapshot"
    (previous / "passages.usearch").write_bytes(existing_graph)
    with sqlite3.connect(database) as db:
        db.execute("UPDATE meta SET value = 'hybrid' WHERE key = 'fast_ready'")
        db.execute("UPDATE meta SET value = '1' WHERE key = 'fast_embedded'")
    assert harness.payload("Rust", *flags, "index", "--fast")["unchanged"] == 1
    assert not previous.exists()
    with sqlite3.connect(database) as db:
        state = dict(db.execute("SELECT key, value FROM meta WHERE key LIKE 'fast_%'"))
    previous = workspace / state["fast_snapshot"]
    assert state["fast_ready"] == "hybrid" and state["fast_embedded"] == "1"
    assert (previous / "passages.usearch").read_bytes() == existing_graph
    assert harness.payload("Rust", *flags, "find", "--fast", "tomato") == result

    note.write_text("Pears and cherries.\n", encoding="utf-8")
    assert harness.payload("Python", *flags, "index")["updated"] == 1
    assert b"stale" in harness.invoke("Rust", *flags, "find", "--fast", "tomato", code=1).stderr
    assert harness.equal(*flags, "find", "pear")["hits"]
    assert harness.payload("Rust", *flags, "find", "pear") == harness.equal(*flags, "find", "pear")
    assert harness.payload("Rust", *flags, "index", "--fast")["unchanged"] == 1
    assert not previous.exists()
    assert harness.payload("Rust", *flags, "find", "--fast", "tomato")["hits"] == []
    assert harness.payload("Rust", *flags, "find", "--fast", "pears")["hits"][0]["file"] == "note.md"

    note.unlink()
    assert harness.payload("Rust", *flags, "index", "--fast")["removed"] == 1
    assert harness.payload("Rust", *flags, "find", "--fast", "pears")["hits"] == []


REGRESSIONS = {
    "database_path": database_path_regression,
    "corpus_identity": corpus_identity_regression,
    "legacy_corpus_identity": legacy_corpus_identity,
    "database_edge_cases": database_edge_cases,
    "unicode": unicode_regression,
    "fast_snapshot": fast_snapshot_regression,
}


def main():
    if len(sys.argv) > 2:
        name = sys.argv[2]
        with tempfile.TemporaryDirectory(prefix="brain-regression-") as directory:
            REGRESSIONS[name](Harness(Path(sys.argv[1]).resolve(), Path(directory)))
        print(f"{name}: passed")
        return

    for name, check in REGRESSIONS.items():
        with tempfile.TemporaryDirectory(prefix="brain-regression-") as directory:
            check(Harness(Path(sys.argv[1]).resolve(), Path(directory)))
        print(f"{name}: passed")

    with tempfile.TemporaryDirectory(prefix="brain-parity-") as directory:
        workspace = Path(directory)
        harness = Harness(Path(sys.argv[1]).resolve(), workspace)
        generated = workspace / "generated"
        generate_notes(generated, 10_000)
        golden(harness, "demo", ROOT / "examples" / "notes", 30, 180)
        golden(harness, "10,000 notes", generated, 10_000, 50_000)
        interoperability(harness)
        cli_contract(harness)


if __name__ == "__main__":
    main()
