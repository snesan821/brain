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
            env={**self.env, **(env or {})}, capture_output=True,
        )
        assert output.returncode == code, (language, args, output.returncode, output.stderr)
        return output

    def payload(self, language, *args, **options):
        return json.loads(self.invoke(language, "--json", *args, **options).stdout)

    def equal(self, *args, env=None):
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
    for query in QUERIES:
        args = ("find", "--", query)
        expected = harness.payload("Python", *python_args, *args)
        # Full deltas include scores, metadata, citation, line range, and the original query.
        actual = harness.payload("Rust", *rust_args, *args)
        assert expected == actual, (name, query, expected, actual)
        if name == "demo":
            assert harness.payload("Rust", "demo", "--", query) == {**expected, "command": "demo"}
    for query in ("greenhouse irrigation", "🔥"):
        args = ("find", "--", query)
        assert (harness.invoke("Python", *python_args, *args).stdout
                == harness.invoke("Rust", *rust_args, *args).stdout)
    assert len(QUERIES) == len(set(QUERIES)) == 40
    print(f"{name}: {len(QUERIES)}/{len(QUERIES)} exact JSON payloads and ordered citations")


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


def main():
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
