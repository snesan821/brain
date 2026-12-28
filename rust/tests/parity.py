"""Compare the Rust binary to the Python CLI from the same checkout."""

import hashlib
import json
import os
import random
import re
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "benchmarks"))
sys.path.insert(0, str(ROOT / "src"))
from bench import generate_notes
from brain_cli.store import COMPACTING, OUTDATED, REDACTION_VERSION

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
            "XDG_CONFIG_HOME": str(workspace / "config-home"),
        }

    def run(self, language, *args, env=None, cwd=None):
        return subprocess.run(
            [*self.commands[language], *map(str, args)], cwd=cwd or self.workspace,
            env={**self.env, **(env or {})}, capture_output=True, timeout=120,
        )

    def invoke(self, language, *args, code=0, env=None, cwd=None):
        output = self.run(language, *args, env=env, cwd=cwd)
        assert output.returncode == code, (language, args, output.returncode, output.stderr[-2000:])
        return output

    def payload(self, language, *args, **options):
        return json.loads(self.invoke(language, "--json", *args, **options).stdout)

    def equal(self, *args, env=None):
        if "find" in args:
            pos = args.index("find") + 1
            args = (*args[:pos], "--legacy-fts5", *args[pos:])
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
    requires_scored = harness.invoke("Rust", *rust_args, "find", "--simd-scores", "seedlings", code=2)
    assert b"--scored-bm25" in requires_scored.stderr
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
        simd = harness.payload("Rust", *rust_args, "find", "--scored-bm25", "--simd-scores", "--", query)
        combined = harness.payload("Rust", *rust_args, "find", "--prune-bm25", "--simd-scores", "--", query)
        assert combined == scored, (name, query, combined, scored)
        assert simd == scored, (name, query, simd, scored)
        assert default["mode"] == "embedded-bm25" and actual["mode"] == "fts5"
        assert scored == {**default, "mode": "scored-bm25"}, (name, query, scored, default)
        if name == "demo":
            assert harness.payload("Rust", "demo", "--", query) == {**expected, "command": "demo", "mode": "bm25"}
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
        if sys.platform != "darwin":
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
            "INSERT INTO vectors SELECT id, 'mixedbread-ai/mxbai-edge-colbert-v0-32m', x'00000000' FROM chunks"
        )
    assert harness.payload("Rust", "index", env=env)["unchanged"] == 3
    assert harness.equal("stats", env=env)["embeddings"]["pending"] == 0
    old.write_text("Edited text with fig and seedlings.\n", encoding="utf-8")
    repeated.unlink()
    indexed = harness.payload("Rust", "index", env=env)
    assert indexed == {
        "schema_version": 1, "command": "index", "added": 0, "updated": 1,
        "removed": 1, "unchanged": 1, "skipped": int(os.name == "posix" and sys.platform != "darwin"), "skipped_folders": 0,
        "notes": 2, "chunks": 7,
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
    # macOS refuses to create names that are not UTF-8.
    if os.name != "posix" or sys.platform == "darwin":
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


def make_chain(root, depth, notes):
    """Create root/d/d/.../d with notes {level: text}, using directory handles past PATH_MAX."""
    handles = [os.open(root, os.O_RDONLY)]
    try:
        for level in range(depth + 1):
            if level in notes:
                note = os.open("note.md", os.O_WRONLY | os.O_CREAT, 0o600, dir_fd=handles[-1])
                os.write(note, notes[level].encode())
                os.close(note)
            if level < depth:
                os.mkdir("d", dir_fd=handles[-1])
                handles.append(os.open("d", os.O_RDONLY, dir_fd=handles[-1]))
    finally:
        for handle in handles:
            os.close(handle)


def remove_chain(root, depth):
    """Remove a chain from make_chain without recursion (shutil.rmtree recurses before 3.13)."""
    handles = [os.open(root, os.O_RDONLY)]
    try:
        for _ in range(depth):
            handles.append(os.open("d", os.O_RDONLY, dir_fd=handles[-1]))
        while True:
            for name in os.listdir(handles[-1]):
                if name != "d":
                    os.unlink(name, dir_fd=handles[-1])
            if len(handles) == 1:
                break
            os.close(handles.pop())
            os.rmdir("d", dir_fd=handles[-1])
    finally:
        for handle in handles:
            os.close(handle)


def deep_folders(harness):
    if os.name != "posix":
        return
    import resource

    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    # Deeper than the 8 MiB main-thread stack allowed a recursive walk. On macOS each mkdir and rmdir takes
    # time in proportion to its depth, so 25,000 levels need about an hour.
    depth = 4_000 if sys.platform == "darwin" else 25_000
    if hard != resource.RLIM_INFINITY and hard < depth + 256:
        print(f"deep_folders: skipped (open file limit {hard})")
        return
    if soft != resource.RLIM_INFINITY and soft < depth + 256:
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (depth + 256, hard))  # children inherit it
        except (ValueError, OSError):
            print(f"deep_folders: skipped (cannot raise the open file limit from {soft})")
            return
    corpus = harness.workspace / "notes"
    corpus.mkdir()
    make_chain(corpus, depth, {0: "Root marker.\n", 3000: "Middle marker.\n", depth: "Bottom marker.\n"})
    try:
        flags = {language: ("--corpus", corpus, "--db", harness.workspace / f"{language}.sqlite3")
                 for language in ("Rust", "Python")}
        indexed = harness.payload("Python", *flags["Python"], "index")
        assert (indexed["notes"], indexed["skipped"], indexed["skipped_folders"]) == (3, 0, 0), indexed
        assert harness.payload("Rust", *flags["Rust"], "index") == indexed
        expected = harness.payload("Python", *flags["Python"], "find", "--legacy-fts5", "marker")
        assert harness.payload("Rust", *flags["Rust"], "find", "--legacy-fts5", "marker") == expected
        assert sorted(hit["file"].count("/") for hit in expected["hits"]) == [0, 3000, depth]
    finally:
        remove_chain(corpus, depth)


def long_lines(harness):
    corpus = harness.workspace / "notes"
    corpus.mkdir()
    (corpus / "brackets.md").write_text("Before.\n" + "[[" * (1 << 20) + "\nAfter [[kept]].\n")
    (corpus / "heading.md").write_text(
        "# a" + " " * 40_000 + "b\n\nBody text.\n\n#" + " " * 40_000 + "\n\n## Closed ##   \n", encoding="utf-8")
    (corpus / "pairs.md").write_text(
        "[]" * 50_000 + "[x" * 50_000 + "]] ![no](skip) [y](z) [[a|b]] [[c]]\n", encoding="utf-8")
    flags = {language: ("--corpus", corpus, "--db", harness.workspace / f"{language}.sqlite3")
             for language in ("Rust", "Python")}
    indexed = harness.payload("Python", *flags["Python"], "index")
    assert harness.payload("Rust", *flags["Rust"], "index") == indexed
    stats = harness.payload("Python", *flags["Python"], "stats")
    rust = harness.payload("Rust", *flags["Rust"], "stats")
    assert {**stats, "indexed_at": None} == {**rust, "indexed_at": None} and stats["links"] == 4, (stats, rust)
    rows = {}
    for language in ("Rust", "Python"):
        with sqlite3.connect(harness.workspace / f"{language}.sqlite3") as connection:
            rows[language] = (connection.execute("SELECT target FROM links ORDER BY rowid").fetchall(),
                              connection.execute("SELECT heading FROM chunks ORDER BY id").fetchall())
    assert rows["Rust"] == rows["Python"], "link or heading rows differ"
    assert {("Closed",), (" ",)} <= set(rows["Python"][1])


def vanishing_notes(harness):
    """Notes that vanish or change mid-run never fail a run, and every skip is warned and counted.

    The racing writers make vanished and changed notes likely but never certain, so the race
    checks only what must hold on every run. Two notes that are always skipped (an unreadable
    note and a hard-linked note) prove that both CLIs count and warn the same way every time.
    """
    corpus = harness.workspace / "notes"
    corpus.mkdir()
    for number in range(300):
        (corpus / f"stable-{number:03}.md").write_text(f"Stable note {number}.\n", encoding="utf-8")
    outside = harness.workspace / "outside.md"
    outside.write_text("Outside note.\n", encoding="utf-8")
    os.link(outside, corpus / "linked.md")
    locked = corpus / "locked.md"
    locked.write_text("Locked note.\n", encoding="utf-8")
    locked.chmod(0)
    always = 1 if os.geteuid() == 0 else 2  # root can read the locked note
    stop = threading.Event()
    body = b"Temporary note.\n" * 65_536

    def vanish():
        # Large, short-lived notes vanish between listing, opening, and reading.
        number = 0
        while not stop.is_set():
            note = corpus / f"zz-vanishing-{number % 8}.md"
            note.write_bytes(body)
            stop.wait(0.001)
            note.unlink(missing_ok=True)
            number += 1

    def rewrite():
        # A note rewritten nonstop changes between its listing and the end of each read.
        number = 0
        while not stop.is_set():
            (corpus / "zz-rewritten.md").write_bytes(body[:(number % 7 + 1) * 131_072])
            number += 1

    def check(output):
        payload = json.loads(output.stdout)
        assert payload["notes"] >= 300 and payload["skipped"] >= always, payload
        counted = payload["skipped"] + payload["skipped_folders"]
        assert counted == output.stderr.count(b"warning: skipping "), output.stderr
        assert output.stderr.count(b"warning: skipping note with more than one hard link: 'linked.md'") == 1
        return payload

    threads = [threading.Thread(target=target, daemon=True) for target in (vanish, rewrite)]
    for thread in threads:
        thread.start()
    raced = {"Rust": 0, "Python": 0}
    try:
        for run in range(10):
            for language in ("Rust", "Python"):
                db = harness.workspace / f"{language}-{run}.sqlite3"
                output = harness.invoke(language, "--json", "index", "--corpus", corpus, "--db", db)
                raced[language] += check(output)["skipped"] - always
                db.unlink()
    finally:
        stop.set()
        for thread in threads:
            thread.join()
    for name in ("zz-rewritten.md", *(f"zz-vanishing-{number}.md" for number in range(8))):
        (corpus / name).unlink(missing_ok=True)
    calm = {}
    for language in ("Rust", "Python"):
        output = harness.invoke(language, "--json", "index", "--corpus", corpus, "--db",
                                harness.workspace / f"{language}-calm.sqlite3")
        calm[language] = check(output)
        assert calm[language]["skipped"] == always and calm[language]["notes"] == 300, calm[language]
    assert calm["Rust"] == calm["Python"], calm
    locked.chmod(0o600)
    print(f"vanishing_notes: every run exited 0; skips caught by the race {raced}; fixed skips identical")


def autosaving_note(harness):
    """A note that an editor keeps saving stays searchable through runs that catch a save."""
    corpus = harness.workspace / "notes"
    corpus.mkdir()
    for number in range(200):
        (corpus / f"stable-{number:03}.md").write_text(f"Stable note {number}.\n", encoding="utf-8")
    draft = corpus / "draft.md"
    header = b"Zephyr draft.\n\n"
    filler = (b"Autosaved paragraph line.\n" * 50 + b"\n") * 3_000
    draft.write_bytes(header + filler)
    flags = {language: ("--corpus", corpus, "--db", harness.workspace / f"{language}.sqlite3")
             for language in ("Rust", "Python")}
    for language in ("Rust", "Python"):
        assert harness.payload(language, *flags[language], "index")["added"] == 201
    stop = threading.Event()

    def autosave():
        # Editors save by renaming a finished copy over the note or by rewriting it in
        # place. Every version on disk starts with the same searchable line.
        number = 0
        staging = harness.workspace / "draft.partial"
        while not stop.is_set():
            number += 1
            size = len(header) + len(filler) - number % 5 * 65_536
            if number % 2:
                staging.write_bytes((header + filler)[:size])
                os.replace(staging, draft)
            else:
                with open(draft, "r+b") as note:
                    note.seek(len(header) + 1_000_000)
                    note.write(b"Edited paragraph %d.\n" % number)
                    note.truncate(size)

    caught = {"Rust": 0, "Python": 0}
    thread = threading.Thread(target=autosave, daemon=True)
    thread.start()
    try:
        for run in range(60):
            for language in ("Rust", "Python"):
                output = harness.invoke(language, "--json", *flags[language], "index")
                payload = json.loads(output.stdout)
                counted = payload["skipped"] + payload["skipped_folders"]
                assert counted == output.stderr.count(b"warning: skipping "), output.stderr
                assert (payload["notes"], payload["removed"]) == (201, 0), (language, run, payload)
                caught[language] += b"changed during indexing" in output.stderr
                found = harness.payload(language, *flags[language], "find", "zephyr")
                assert [hit["file"] for hit in found["hits"]] == ["draft.md"], (language, run, found)
            if run >= 4 and min(caught.values()) >= 2:
                break
    finally:
        stop.set()
        thread.join()
    assert all(caught.values()), caught
    print(f"autosaving_note: the note stayed searchable; runs that caught a save {caught}")


def open_file_limit(harness):
    """A tree deeper than the open-file limit is indexed down to the limit, and the folder
    past it is counted in skipped_folders."""
    if os.name != "posix":
        return
    import resource

    depth, limit = 3000, 256
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if hard != resource.RLIM_INFINITY and hard < depth + 256:
        print(f"open_file_limit: skipped (open file limit {hard})")
        return
    resource.setrlimit(resource.RLIMIT_NOFILE, (depth + 256, hard))  # to build the tree
    corpus = harness.workspace / "notes"
    corpus.mkdir()
    make_chain(corpus, depth, {0: "Root marker.\n", 100: "Shallow marker.\n", depth: "Bottom marker.\n"})
    try:
        resource.setrlimit(resource.RLIMIT_NOFILE, (limit, hard))  # children inherit it
        payloads = {}
        for language in ("Rust", "Python"):
            flags = ("--corpus", corpus, "--db", harness.workspace / f"{language}.sqlite3")
            for run in range(2):
                output = harness.invoke(language, "--json", *flags, "index")
                assert b"open files" in output.stderr, output.stderr[-500:]
            payloads[language] = json.loads(output.stdout)
        assert payloads["Rust"] == payloads["Python"], payloads
        assert (payloads["Rust"]["unchanged"], payloads["Rust"]["skipped_folders"]) == (2, 1), payloads
    finally:
        resource.setrlimit(resource.RLIMIT_NOFILE, (depth + 256, hard))
        remove_chain(corpus, depth)
        resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))


def case_identity(harness):
    probe = harness.workspace / "CaseProbe"
    probe.mkdir()
    if not (harness.workspace / "caseprobe").is_dir():
        print("case_identity: skipped (case-sensitive file system)")
        return
    corpus = probe / "Notes"
    corpus.mkdir()
    (corpus / "probe.md").write_text("Case probe alpha.\n", encoding="utf-8")
    typed = harness.workspace / "caseprobe" / "notes"
    env = {"XDG_DATA_HOME": str(harness.workspace / "data")}
    assert harness.payload("Python", "index", "--corpus", typed, env=env)["added"] == 1
    for language, path in (("Rust", corpus), ("Rust", typed), ("Python", corpus)):
        assert harness.payload(language, "index", "--corpus", path, env=env)["unchanged"] == 1, (language, path)
    assert len(list((harness.workspace / "data" / "brain").glob("index-*.sqlite3"))) == 1
    db = harness.workspace / "shared.sqlite3"
    assert harness.payload("Rust", "index", "--corpus", typed, "--db", db)["added"] == 1
    assert harness.payload("Python", "index", "--corpus", typed, "--db", db)["unchanged"] == 1
    assert harness.equal("find", "alpha", "--corpus", corpus, "--db", db)["hits"]
    print("case_identity: both CLIs share one index for differently cased corpus paths")


def mac_folders(harness):
    """Side files, the closed folders of a drive, names with the accent apart and a parent that may not be listed."""
    parent = harness.workspace / "closed"
    corpus = parent / "notes"
    private = corpus / unicodedata.normalize("NFD", "Privé")
    private.mkdir(parents=True)
    (private / "secret.md").write_text("Kiln secret.\n", encoding="utf-8")
    (corpus / "note.md").write_text("Kiln note.\n", encoding="utf-8")
    (corpus / "._note.md").write_bytes(b"\0\5\x16\7kiln")
    (corpus / ".Trashes").mkdir()
    (corpus / ".Trashes" / "old.md").write_text("Kiln trash.\n", encoding="utf-8")
    env = {"BRAIN_PARSE_EXCLUDE": json.dumps([unicodedata.normalize("NFC", "Privé/**")], ensure_ascii=False)}
    if sys.platform in ("darwin", "linux"):
        parent.chmod(0o300)
    try:
        for language in ("Rust", "Python"):
            flags = ("--corpus", corpus, "--db", harness.workspace / f"{language}.sqlite3")
            assert harness.payload(language, *flags, "index", env=env)["notes"] == 1, language
            assert [hit["file"] for hit in harness.equal(*flags, "find", "kiln", env=env)["hits"]] == ["note.md"]
    finally:
        parent.chmod(0o700)


def exclude_in_any_case(harness):
    """Where the disk takes a name in either case, an exclude pattern does too. A second name for the file stands in for such a disk."""
    corpus = harness.workspace / "notes"
    (corpus / "Private").mkdir(parents=True)
    (corpus / "Private" / "a.md").write_text("Kiln.\n", encoding="utf-8")
    (corpus / "Secret.md").write_text("Kiln.\n", encoding="utf-8")
    apart = not (corpus / "pRIVATE").exists()
    if apart:
        (corpus / "sECRET.MD").hardlink_to(corpus / "Secret.md")
    env = {"BRAIN_PARSE_EXCLUDE": '["private/**", "secret.md"]'}
    for language in ("Rust", "Python"):
        counts = harness.payload(language, "--corpus", corpus, "--db", harness.workspace / f"{language}.sqlite3", "index", env=env)
        assert (counts["notes"], counts["skipped"]) == (int(apart), 0), (language, counts)


def argument_parity(harness):
    corpus = harness.workspace / "notes"
    corpus.mkdir()
    (corpus / "note.md").write_text("Alpha 5 beta 2026-01-02.\n", encoding="utf-8")
    flags = ("--corpus", corpus, "--db", harness.workspace / "index.sqlite3")
    harness.payload("Rust", *flags, "index")
    tokens = ("-.5", "-1e5", "-1.", "-1.5", "-1e", "-\N{ARABIC-INDIC DIGIT ONE}", "-0", "-00", "-1_000", "-5\n",
              "-x", "-", "-1e+5", "-1.5e3", "-e5", "-0x10", "-1E9", "-1.e3", "-1..2", "-12345678901234567890")
    for token in tokens:
        for command in ("find", "ask", "why", "recent"):
            codes = {language: harness.run(language, *flags, command, token).returncode
                     for language in ("Rust", "Python")}
            assert codes["Rust"] == codes["Python"], (command, token, codes)
    counts = ("9" * 4500, "0" * 4500 + "7", "-" + "0" * 4500, "-" + "1" * 4500, "1" * 100_000,
              "\N{ARABIC-INDIC DIGIT ONE}" * 5000, "1_" * 3000 + "1")
    for value in counts:
        for option, command in (("--days", "recent"), ("--limit", "find")):
            args = (*flags, command, "alpha", option, value)
            codes = {language: harness.run(language, "--json", *args).returncode for language in ("Rust", "Python")}
            assert codes["Rust"] == codes["Python"], (option, value[:12], codes)
            if codes["Rust"] == 0:
                harness.equal(*args)  # same payload, too


def config_errors(harness):
    workspace = harness.workspace
    (workspace / "notes").mkdir()
    (workspace / "loop").symlink_to(workspace / "loop")
    binary = workspace / "binary.toml"
    binary.write_bytes(b"\xff\xfe[brain]\n")
    nested = workspace / "nested.toml"
    nested.write_text("value = " + "[" * 50_000 + "]" * 50_000 + "\n", encoding="utf-8")
    for args, message in ((("index", "--corpus", "loop"), b""), (("index", "--config", "loop"), b""),
                          (("stats", "--config", binary), f"invalid TOML in {binary}".encode()),
                          (("stats", "--config", nested), f"invalid TOML in {nested}".encode())):
        for language in ("Rust", "Python"):
            failed = harness.invoke(language, *args, code=1)
            assert failed.stderr.startswith(b"brain: ") and message in failed.stderr, (language, failed.stderr)
            assert b"Traceback" not in failed.stderr and b"panicked" not in failed.stderr


def terminal_controls(harness):
    corpus = harness.workspace / "notes"
    corpus.mkdir()
    (corpus / "\x1b[31mred 2026-01-02.md").write_text(
        "Decision: alert \x1b]0;title\x07 text\twith tab\x9b\nsecond line\n", encoding="utf-8")
    rtl, isolate, close = "\N{RIGHT-TO-LEFT OVERRIDE}", "\N{RIGHT-TO-LEFT ISOLATE}", "\N{POP DIRECTIONAL ISOLATE}"
    (corpus / f"invoice{rtl}dm.exe 2026-01-03.md").write_text(
        f"Alert from {isolate}bidi{close} text.\n", encoding="utf-8")
    # Directional marks in right-to-left text print unchanged.
    arabic = ("\N{ARABIC LETTER ALEF}\N{ARABIC LETTER LAM}\N{ARABIC LETTER SEEN}\N{ARABIC LETTER LAM}"
              "\N{ARABIC LETTER ALEF}\N{ARABIC LETTER MEEM}\N{RIGHT-TO-LEFT MARK}")
    (corpus / f"{arabic} 2026-01-04.md").write_text(
        f"Alert: {arabic} (2026)\N{ARABIC LETTER MARK} and \N{LEFT-TO-RIGHT MARK}mixed text.\n", encoding="utf-8")
    outputs = {}
    for language in ("Rust", "Python"):
        flags = ("--corpus", corpus, "--db", harness.workspace / f"{language}.sqlite3")
        index = harness.invoke(language, *flags, "index").stdout
        found = [harness.invoke(language, *flags, command, "alert").stdout for command in ("find", "ask", "why")]
        outputs[language] = (index, *found)
    assert outputs["Rust"] == outputs["Python"], outputs
    text = b"".join(outputs["Rust"])
    assert not any(byte in text for byte in (b"\x1b", b"\x07", "\x9b".encode())), text
    assert b"\\x1b[31mred 2026-01-02.md:1 (2026-01-02 \xc2\xb7 decision)\n" in text, text
    assert b"\\x9b\nsecond line\n" in text and b"skipped: 0\nskipped_folders: 0\n" in outputs["Rust"][0]
    assert not any(character.encode() in text for character in (rtl, isolate, close)), text
    assert b"invoice\\u%04xdm.exe 2026-01-03.md:1" % ord(rtl) in text, text
    assert b"Alert from \\u%04xbidi\\u%04x text." % (ord(isolate), ord(close)) in text, text
    assert f"{arabic} 2026-01-04.md:1 (2026-01-04)\n".encode() in text, text
    marks = "\N{ARABIC LETTER MARK} and \N{LEFT-TO-RIGHT MARK}"
    assert f"Alert: {arabic} (2026){marks}mixed text.\n".encode() in text, text


CUSTOM_CONFIG = """[search]
weights = {body = 1.0, heading = 2.5, path = 0.1}

[parse]
exclude = ["batch-09/**", "**/*-trail-*.md"]
decision_markers = ["Status", "We chose", "Decision:"]
max_lines = 3
max_chars = 120
frontmatter_date_keys = ["updated", "date"]
"""


def golden_custom(harness, name, corpus, full_notes):
    """The same 40 queries with non-default [search] and [parse] settings in both CLIs."""
    config = harness.workspace / f"custom-{len(name)}.toml"
    config.write_text(CUSTOM_CONFIG, encoding="utf-8")
    python_args = ("--config", config, "--corpus", corpus, "--db", harness.workspace / f"{len(name)}-py-custom.sqlite3")
    rust_args = ("--config", config, "--corpus", corpus, "--db", harness.workspace / f"{len(name)}-rs-custom.sqlite3")
    indexed = harness.payload("Python", *python_args, "index")
    assert harness.payload("Rust", *rust_args, "index") == indexed
    assert 0 < indexed["notes"] < full_notes, indexed
    for query in QUERIES:
        for command in ("find", "why"):
            args = (command, "--", query)
            if command == "find":
                args = (command, "--legacy-fts5", "--", query)
            expected = harness.payload("Python", *python_args, *args)
            assert harness.payload("Rust", *rust_args, *args) == expected, (name, command, query)
    stats = [harness.payload(language, *args, "stats") for language, args in (("Rust", rust_args), ("Python", python_args))]
    for item in stats:
        item.pop("indexed_at")
    assert stats[0] == stats[1], stats
    print(f"{name}, custom config: {len(QUERIES)}/{len(QUERIES)} exact find and why payloads "
          f"({indexed['notes']} of {full_notes} notes after exclude)")


def toml_value(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, dict):
        return "{" + ", ".join(f"{key} = {toml_value(item)}" for key, item in value.items()) + "}"
    return "[" + ", ".join(toml_value(item) for item in value) + "]"


# key, user value, project value, environment variable and text, flag
MATRIX = (
    ("brain.corpus", "u-notes", "p-notes", ("BRAIN_CORPUS", "e-notes"), ("--corpus", "f-notes")),
    ("brain.database", "u.sqlite3", "p.sqlite3", ("BRAIN_DB", "e.sqlite3"), ("--db", "f.sqlite3")),
    ("brain.inbox", "u-in", "p-in", ("BRAIN_INBOX", "e-in"), None),
    ("brain.read_only", True, False, ("BRAIN_READ_ONLY", "1"), None),
    ("search.limit", 3, 4, ("BRAIN_SEARCH_LIMIT", "5"), None),
    ("search.hybrid", True, False, ("BRAIN_SEARCH_HYBRID", "true"), None),
    ("search.weights", {"body": 2.0}, {"heading": 1.5}, ("BRAIN_SEARCH_WEIGHTS", "{path = 0.9}"), None),
    ("parse.exclude", ["u/**"], ["p/**"], ("BRAIN_PARSE_EXCLUDE", '["e/**"]'), None),
    ("parse.decision_markers", ["U:"], ["P:"], ("BRAIN_PARSE_DECISION_MARKERS", '["E:"]'), None),
    ("parse.max_lines", 5, 6, ("BRAIN_PARSE_MAX_LINES", "7"), None),
    ("parse.max_chars", 500, 600, ("BRAIN_PARSE_MAX_CHARS", "700"), None),
    ("parse.frontmatter_date_keys", ["u"], ["p"], ("BRAIN_PARSE_FRONTMATTER_DATE_KEYS", '["e"]'), None),
    ("mcp.tools", ["search"], ["search", "ask"], ("BRAIN_MCP_TOOLS", '["why"]'), None),
    ("mcp.index_on_start", False, True, ("BRAIN_MCP_INDEX_ON_START", "0"), None),
)


def config_entry(payload, key):
    return next(entry for entry in payload["settings"] if entry["key"] == key)


def config_precedence(harness):
    """Every key: default < user config < project config < environment < flag, in both CLIs."""
    workspace = harness.workspace
    user_dir = workspace / "config-home" / "brain"
    user_dir.mkdir(parents=True)
    project_dir = workspace / "project"
    project_dir.mkdir()
    sources = []
    for key, user, project, (variable, text), flag in MATRIX:
        table, name = key.split(".")
        (user_dir / "brain.toml").unlink(missing_ok=True)
        (project_dir / "brain.toml").unlink(missing_ok=True)
        steps = [("default", {}, ())]
        steps.append(("user", {}, ()))
        steps.append(("project", {}, ()))
        steps.append(("env", {variable: text}, ()))
        if flag:
            steps.append(("flag", {variable: text}, flag))
        for source, env, flags in steps:
            if source == "user":
                (user_dir / "brain.toml").write_text(f"[{table}]\n{name} = {toml_value(user)}\n", encoding="utf-8")
            if source == "project":
                (project_dir / "brain.toml").write_text(f"[{table}]\n{name} = {toml_value(project)}\n", encoding="utf-8")
            payloads = [harness.payload(language, *flags, "config", env=env, cwd=project_dir)
                        for language in ("Python", "Rust")]
            assert payloads[0] == payloads[1], (key, source, payloads)
            entry = config_entry(payloads[0], key)
            assert entry["source"] == source, (key, source, entry)
            sources.append(source)
    print(f"config_precedence: {len(MATRIX)} keys, {len(sources)} source checks, identical JSON in both CLIs")


def config_errors_exit_2(harness):
    """Unknown keys and invalid values exit 2 with the same message in both CLIs."""
    workspace = harness.workspace
    config = workspace / "brain.toml"
    cases = (
        ("[serach]\nlimit = 1\n", "unknown setting 'serach'"),
        ("[search]\nlimt = 1\n", "unknown setting 'search.limt'"),
        ("[search]\nweights = {title = 1.0}\n", "unknown setting 'search.weights.title'"),
        ("[[import]]\nkind = \"files\"\nfrom = \"x\"\nfolder = \"y\"\n", "unknown setting 'import.folder'"),
        ("corpus = \"x\"\n", "unknown setting 'corpus'"),
        ("[search]\nlimit = 0\n", "invalid setting 'search.limit'"),
        ("[search]\nlimit = \"10\"\n", "invalid setting 'search.limit'"),
        ("[search]\nhybrid = \"yes\"\n", "invalid setting 'search.hybrid'"),
        ("[search]\nweights = {body = -1}\n", "invalid setting 'search.weights'"),
        ("[parse]\nmax_lines = 1.5\n", "invalid setting 'parse.max_lines'"),
        ("[parse]\nexclude = [\"\"]\n", "invalid setting 'parse.exclude'"),
        ("[parse]\nfrontmatter_date_keys = [\"a b\"]\n", "invalid setting 'parse.frontmatter_date_keys'"),
        ("[mcp]\ntools = [\"nope\"]\n", "invalid setting 'mcp.tools'"),
        ("[brain]\ninbox = \"../outside\"\n", "invalid setting 'brain.inbox'"),
        ("[brain]\ninbox = \" \"\n", "invalid setting 'brain.inbox'"),
        ("[brain]\ninbox = \"~\"\n", "invalid setting 'brain.inbox'"),
        ("[brain]\ninbox = \"a/ b\"\n", "invalid setting 'brain.inbox'"),
        ("[brain]\ninbox = \"a\\tb\"\n", "invalid setting 'brain.inbox'"),
        ("[brain]\ncorpus = \"  \"\n", "invalid setting 'brain.corpus'"),
        ("[[import]]\nkind = \"mystery\"\nfrom = \"x\"\n", "invalid setting 'import.kind'"),
        ("[[import]]\nfrom = \"x\"\n", "invalid setting 'import.kind'"),
        ("brain = 3\n", "invalid setting 'brain'"),
    )
    for text, message in cases:
        config.write_text(text, encoding="utf-8")
        outputs = [harness.invoke(language, "config", code=2) for language in ("Python", "Rust")]
        assert outputs[0].stderr == outputs[1].stderr, (text, outputs)
        assert message.encode() in outputs[0].stderr and str(config).encode() in outputs[0].stderr, outputs[0].stderr
        assert not outputs[0].stdout and not outputs[1].stdout
    config.unlink()
    environment = (
        ({"BRAIN_SEARCH_LIMIT": "abc"}, "invalid BRAIN_SEARCH_LIMIT"),
        ({"BRAIN_SEARCH_LIMIT": "1001"}, "invalid BRAIN_SEARCH_LIMIT"),
        ({"BRAIN_READ_ONLY": "yes"}, "invalid BRAIN_READ_ONLY"),
        ({"BRAIN_PARSE_EXCLUDE": '["a"'}, "invalid BRAIN_PARSE_EXCLUDE"),
        ({"BRAIN_PARSE_EXCLUDE": '["a"]\nx = 1'}, "invalid BRAIN_PARSE_EXCLUDE"),
        ({"BRAIN_SEARCH_WEIGHTS": "{size = 1}"}, "invalid BRAIN_SEARCH_WEIGHTS"),
        ({"BRAIN_CORPUS": "   "}, "invalid BRAIN_CORPUS"),
        ({"BRAIN_INBOX": "  "}, "invalid BRAIN_INBOX"),
        ({"BRAIN_INBOX": "~/inbox"}, "invalid BRAIN_INBOX"),
    )
    for env, message in environment:
        outputs = [harness.invoke(language, "config", env=env, code=2) for language in ("Python", "Rust")]
        assert outputs[0].stderr == outputs[1].stderr, (env, outputs)
        assert message.encode() in outputs[0].stderr
    # Human output matches too.
    user = workspace / "config-home" / "brain"
    user.mkdir(parents=True)
    (user / "brain.toml").write_text(
        '[brain]\ncorpus = "~/nowhere"\n[parse]\nexclude = ["a/**", "é/**"]\n[[import]]\nkind = "obsidian"\nfrom = "~/vault"\n',
        encoding="utf-8")
    texts = [harness.invoke(language, "config").stdout for language in ("Python", "Rust")]
    assert texts[0] == texts[1], texts
    assert b"import obsidian from \"~/vault\"  (user " in texts[0]
    print(f"config_errors_exit_2: {len(cases)} file cases and {len(environment)} environment cases exit 2 with identical messages")


def parse_settings(harness):
    """[parse] settings, the settings fingerprint, and rebuilds behave the same in both CLIs."""
    workspace = harness.workspace
    corpus = workspace / "notes"
    (corpus / "drafts").mkdir(parents=True)
    (corpus / "archive" / "old").mkdir(parents=True)
    (corpus / "front.md").write_text(
        "---\ntitle: Front\nupdated: '2026-03-04T10:00'\ndate: 2026-01-02\n---\n\nKiln frontmatter note.\n\n"
        "Status: kiln vents open.\n", encoding="utf-8")
    (corpus / "open-front.md").write_text("---\ndate: 2026-05-06\nKiln never closed.\n", encoding="utf-8")
    (corpus / "keys 2026-07-08.md").write_text(
        "---\ndated: 2026-09-09\nmodified: soon\ncreated: 2026-02-03\n---\nKiln created key.\n", encoding="utf-8")
    (corpus / "markers.md").write_text(
        "DECİSİON: kiln upper dotted.\n\n- **we chose** kiln bold.\n\nIndecision about kiln.\n\n"
        "1) Decided kiln numbered.\n\nStatusé kiln accent.\n\nstatus_kiln underscore.\n\n"
        + "kiln " * 60 + "\n" + "\n".join(f"kiln line {n}" for n in range(9)) + "\n", encoding="utf-8")
    (corpus / "drafts" / "draft.md").write_text("Kiln draft.\n", encoding="utf-8")
    (corpus / "archive" / "old" / "a.tmp.md").write_text("Kiln archive.\n", encoding="utf-8")
    (corpus / "b.tmp.md").write_text("Kiln root tmp.\n", encoding="utf-8")
    configs = {
        "default": "",
        "custom": '[parse]\nexclude = ["archive/**", "*.tmp.md", "**/drafts"]\ndecision_markers = ["Status", "we chose", "decısıon"]\n'
                  'max_lines = 2\nmax_chars = 90\nfrontmatter_date_keys = ["updated", "created"]\n',
        "no-markers": "[parse]\ndecision_markers = []\nfrontmatter_date_keys = []\n",
    }
    for label, text in configs.items():
        config = workspace / f"{label}.toml"
        config.write_text(text, encoding="utf-8")
        results = {}
        for language in ("Python", "Rust"):
            args = ("--config", config, "--corpus", corpus, "--db", workspace / f"{label}-{language}.sqlite3")
            results[language] = [harness.payload(language, *args, "index")] + [
                harness.payload(language, *args, *command)
                for command in (("find", "--legacy-fts5", "kiln", "-n", "50"), ("why", "kiln", "-n", "50"),
                                ("recent", "kiln", "--days", "100000", "-n", "50"), ("stats",))]
            results[language][-1].pop("indexed_at")
        assert results["Python"] == results["Rust"], label
        if label == "custom":
            files = {hit["file"] for hit in results["Rust"][1]["hits"]}
            assert files == {"front.md", "open-front.md", "keys 2026-07-08.md", "markers.md"}, files
            dates = {hit["file"]: hit["date"] for hit in results["Rust"][3]["hits"]}
            # updated wins over date; created is used when updated is missing; an unclosed block gives no date.
            assert dates == {"keys 2026-07-08.md": "2026-02-03", "front.md": "2026-03-04"}, dates
    # Changing [parse] after indexing: both CLIs refuse until a rebuild, and either CLI can rebuild.
    default = ("--corpus", corpus, "--db", workspace / "shared.sqlite3")
    custom = ("--config", workspace / "custom.toml", *default)
    harness.payload("Python", *default, "index")
    for language in ("Python", "Rust"):
        for command in (("find", "kiln"), ("index",), ("stats",)):
            failed = harness.invoke(language, *custom, *command, code=1)
            assert failed.stderr == b"brain: settings changed; run brain index --rebuild\n", (language, failed.stderr)
    rebuilt = harness.payload("Rust", *custom, "index", "--rebuild")
    assert rebuilt["added"] == rebuilt["notes"] == 4 and rebuilt["removed"] == 0, rebuilt
    assert harness.equal(*custom, "find", "kiln")["hits"]
    harness.invoke("Rust", *default, "find", "kiln", code=1)
    assert harness.payload("Python", *default, "index", "--rebuild")["notes"] == 7
    assert harness.payload("Rust", *default, "index")["unchanged"] == 7
    # Weights change ranking only, so they need no rebuild.
    weighted = workspace / "weights.toml"
    weighted.write_text("[search]\nweights = {body = 0.5, heading = 3, path = 0}\nlimit = 3\n", encoding="utf-8")
    args = ("--config", weighted, *default, "find", "kiln")
    weighted_default = harness.payload("Rust", *args)
    assert weighted_default["mode"] == "fts5"
    assert weighted_default == harness.equal(*args)
    assert len(weighted_default["hits"]) == 3
    assert len(harness.payload("Rust", *args, "-n", "5")["hits"]) == 5
    hybrid = workspace / "hybrid.toml"
    hybrid.write_text("[search]\nhybrid = true\n", encoding="utf-8")
    assert b"Python-only" in harness.invoke("Rust", "--config", hybrid, *default, "find", "kiln", code=1).stderr
    for language, mode in (("Rust", "embedded-bm25"), ("Python", "bm25")):
        result = harness.payload(language, "--config", hybrid, *default, "find", "kiln", "--no-hybrid")
        assert result["mode"] == mode and result["hits"]
    print("parse_settings: 3 configs identical in both CLIs; settings-changed refusal and cross-CLI rebuild passed")


def kept_chats(harness):
    """Passages of a chat that brain keep wrote carry the day of their file in both CLIs, whatever days they speak of."""
    corpus = harness.workspace / "notes"
    (corpus / "brain-chats").mkdir(parents=True)
    text = "---\ndate: 2027-01-04\nkind: chat\n---\n# 2027-01-04 chat\n\nuser: The dentist is on 2027-03-02.\n"
    (corpus / "brain-chats" / "2027-01-04-0a1b2c3d.md").write_text(text, encoding="utf-8")
    (corpus / "other.md").write_text(text, encoding="utf-8")
    for language in ("Python", "Rust"):
        args = ("--corpus", corpus, "--db", harness.workspace / f"{language}.sqlite3")
        harness.payload(language, *args, "index")
        hits = harness.payload(language, *args, "find", "--legacy-fts5", "dentist")["hits"]
        assert {hit["file"]: hit["date"] for hit in hits} == {
            "brain-chats/2027-01-04-0a1b2c3d.md": "2027-01-04", "other.md": "2027-03-02"}, (language, hits)


def init_command(harness):
    """brain init writes the same user config and index summary in both CLIs."""
    workspace = harness.workspace
    results = {}
    for language in ("Python", "Rust"):
        home = workspace / f"{language}-config"
        env = {"XDG_CONFIG_HOME": str(home), "XDG_DATA_HOME": str(workspace / f"{language}-data")}
        target = workspace / f"{language}-notes"
        first = harness.payload(language, "init", target, env=env)
        (target / "one.md").write_text("Decision: keep init simple.\n", encoding="utf-8")
        second = harness.payload(language, "init", target, env=env)
        failed = harness.invoke(language, "init", workspace / "elsewhere", env=env, code=1)
        found = harness.payload(language, "why", "init", env=env, cwd=workspace)
        config = (home / "brain" / "brain.toml").read_text(encoding="utf-8")
        results[language] = (
            {**first, "corpus": None, "config": None}, {**second, "corpus": None, "config": None},
            failed.stderr.replace(str(home).encode(), b"HOME"), [hit["cite"] for hit in found["hits"]],
            config.replace(str(target), "TARGET"),
        )
        assert first["created_corpus"] and first["created_config"] and not second["created_config"]
        assert second["index"]["added"] == 1 and found["hits"][0]["cite"] == "one.md:1"
    assert results["Python"] == results["Rust"], results
    print("init_command: identical user config, summaries, refusal and follow-up search")


def redaction(harness):
    """Both CLIs redact keys before indexing, return identical hits, and keep keys out of the index file."""
    corpus = harness.workspace / "notes"
    corpus.mkdir()
    # Fake keys are assembled at run time so this file holds no key-shaped text.
    key = "gh" + "p_" + "Q7" * 18
    aws = "AK" + "IA" + "Q" * 16
    openai = "sk-" + "proj-" + "a1B2" * 6
    edge = "task-" + "sk-" + "learn-and-the-other-packages"  # words, so it stays
    accent = "\N{LATIN SMALL LETTER E WITH ACUTE}"
    begin, end = "-----" + "BEGIN" + " RSA PRIVATE KEY-----", "-----" + "END" + " RSA PRIVATE KEY-----"
    pgp_begin = "-----" + "BEGIN" + " PGP PRIVATE KEY BLOCK-----"
    pgp_end = "-----" + "END" + " PGP PRIVATE KEY BLOCK-----"
    secret_begin, secret_end = pgp_begin.replace("PRIVATE", "SECRET"), pgp_end.replace("PRIVATE", "SECRET")
    lines = [
        f"# Vault {key}", "", f"kiln token {key} and {aws}.", f"x{edge} kiln", f"{accent}{openai} kiln",
        f"_{edge} kiln", f"{key}{key} kiln", "risk-1026-notes kiln", "", "Kiln key below.", begin,
        *[f"MIIE{number:04}kiln" for number in range(40)], end, "after the block kiln", "",
        begin, "AAAAkiln", "\t", "kiln after a tab-only line", "", f"Decision: kiln {openai}", "",
        # A PGP key as gpg exports it, and an encrypted PEM key: a blank line follows the headers.
        "PGP kiln key below.", pgp_begin, "", *[f"lQVY{number:04}kilnABCDEFGH" for number in range(20)], "=Ab12",
        pgp_end, "after the pgp block kiln", "", begin, "Proc-Type: 4,ENCRYPTED", "DEK-Info: AES-128-CBC,00", "",
        *[f"ENCB{number:04}kilnABCD+/EF" for number in range(20)], end, "after the encrypted block kiln", "",
        pgp_begin, "Version: kiln 1", "", "QUIT0000kilnABCDEFGH", "", "kiln after an unfinished pgp block", "",
        # The same keys indented in a list item and quoted, PGP 2's SECRET markers, and a start line
        # written in prose, whose next paragraph is not key data and stays.
        "- kiln list key:", *[f"    {line}" for line in (begin, "Proc-Type: 4,ENCRYPTED", "DEK-Info: AES-128-CBC,00")],
        "", *[f"    INDT{number:04}kilnABCDEFGH" for number in range(10)], f"    {end}", "", "kiln after the list key", "",
        *[f"> {line}" for line in (secret_begin, "Comment: kiln", "")],
        *[f"> SECR{number:04}kilnABCDEFGH" for number in range(10)], f"> {secret_end}", "", "kiln after the quote",
        "", "Kiln keys start with", begin, "", "The kiln schedule moved to Tuesday. It needs two people.", "",
    ]
    (corpus / "vault.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (corpus / "plain.md").write_text("Plain kiln note.\n", encoding="utf-8")
    secrets = (key, aws, openai, "MIIE0", "AAAAkiln", "lQVY0", "ENCB0", "QUIT0", "INDT0", "SECR0")
    databases = {}
    for language in ("Rust", "Python"):
        databases[language] = harness.workspace / f"{language}.sqlite3"
        harness.payload(language, "--corpus", corpus, "--db", databases[language], "index")
    rows = {}
    for language, db in databases.items():
        data = db.read_bytes().lower()
        assert not any(secret.lower().encode() in data for secret in secrets), language
        assert edge.lower().encode() in data, language
        assert b"the kiln schedule moved to tuesday" in data, language
        with sqlite3.connect(db) as connection:
            rows[language] = connection.execute("SELECT line, end, heading, date, decision, text FROM chunks"
                                                " ORDER BY line").fetchall()
    assert rows["Rust"] == rows["Python"]
    commands = (("find", "kiln", "-n", "50"), ("why", "kiln", "-n", "50"), ("ask", "vault"),
                ("recent", "kiln", "--days", "100000"), ("stats",))
    for language, db in databases.items():
        for command in commands:
            payload = harness.equal("--corpus", corpus, "--db", db, *command)
            text = json.dumps(payload)
            assert not any(secret in text for secret in secrets), (language, command)
    # An index written before redaction or under older rules: both CLIs refuse to read it, and the next
    # index run rebuilds every note and overwrites the old text.
    for language, db in databases.items():
        with sqlite3.connect(db) as connection:
            connection.execute("DELETE FROM meta WHERE key IN ('parse_fingerprint', 'redaction')")
            connection.execute("UPDATE chunks SET text = text || ' ' || ?", (key,))
        for mark in (None, "1", "pending"):
            if mark:
                with sqlite3.connect(db) as connection:
                    connection.execute("INSERT OR REPLACE INTO meta VALUES ('redaction', ?)", (mark,))
            for reader in databases:
                for command in commands:
                    refused = harness.invoke(reader, "--corpus", corpus, "--db", db, *command, code=1)
                    assert (refused.stdout, refused.stderr) == (b"", f"brain: {OUTDATED}\n".encode()), (reader, command)
        rebuilt = harness.payload(language, "--corpus", corpus, "--db", db, "index")
        assert (rebuilt["added"], rebuilt["unchanged"], rebuilt["notes"]) == (2, 0, 2), rebuilt
        assert key.lower().encode() not in db.read_bytes().lower()
        assert harness.payload(language, "--corpus", corpus, "--db", db, "index")["unchanged"] == 2
    print(f"redaction: {len(secrets)} key shapes kept out of both indexes; identical chunks and hits; legacy rebuild")


def redaction_rules(harness):
    """Both CLIs hide the same parts of random text full of keys, passwords, line breaks and near misses, and mask
    keys in file names, warnings, errors and settings the same way."""
    pieces = [
        "password", "Password", "pass", "PW", "api key", "API-KEY", "client_secret", "token", "tokens", "Bearer", "com", "1",
        "is", "was", "changed to", "now", "for", "the", "kiln", "to", " ", " ", " ", "  ", "\t", "\n", "\n", "\n> ", "\n   ",
        "\n\n", ":", ": ", " = ", "=", "|", " -> ", " - ", "*", "**", "_", "`", '"', "'", "(", ")", ".", ",", "!", "\\", "\\\n",
        "sk-", "sk-proj-", "AIza", "hf_", "gh" + "p_", "github_pat_", "glpat-", "xoxb-", "AK" + "IA", "sk_live_", "g", "h", "p_",
        "aB3xY9", "QWERTYUI", "OPASDFGH", "abcdefghij", "x1Y2z3W4v5", "0123456789abcdef", "-", "\u00e9", "\u017f", "\u212a",
        "\U0001f9ea", "\u00a0", "\x0b", "\x1c", "\u2028", "hunter2x", "Tr0ub4dor&3", "2026-12-05", "v1.2.3", "16-character",
        "https://", "postgres://bob:", "@db/x", "note.md", "${X_1}", "<x1>", "[redacted]", "Version: x", "MIIEkilnABCDEFGH0123",
        "-----" + "BEGIN" + " RSA PRIVATE KEY-----", "-----" + "END" + " RSA PRIVATE KEY-----", "```", "- ", "# ",
        "\u2014-" + "BEGIN" + " PRIVATE KEY\u2014-", "-----" + "BEGIN" + " RSA", "PRIVATE KEY-----", "\n\n", "\n\n", "=Ab12", "1. ",
        "MIIEkilnABCDEFGH0123\n\n",
    ]
    choose = random.Random(1222)
    corpus = harness.workspace / "notes"
    (corpus / ("AK" + "IA" + "Q" * 16)).mkdir(parents=True)
    texts = ["".join(choose.choices(pieces, k=choose.randint(1, 24))) for _ in range(30_000)]
    # Every made-up secret and every harmless look-alike of the Python tests, whole and cut into each other.
    sys.path.insert(0, str(ROOT / "tests"))
    import made_up

    sets = sorted((ROOT / "tests" / "data").glob("secrets_*.txt")) + sorted((ROOT / "tests" / "data").glob("harmless_*.txt"))
    filled = [made_up.fill(case, seed)[0] for path in sets for case in made_up.cases(path.read_text(encoding="utf-8")) for seed in (0, 1)]
    texts += filled
    for _ in range(10_000):
        one, other = choose.choice(filled), choose.choice(filled)
        texts.append(one[:choose.randint(0, len(one))] + choose.choice(pieces) + other[choose.randint(0, len(other)):])
    # Texts made from each rule, and words of the rules without anything else, which is what the shortcuts look at.
    import rule_texts
    from brain_cli import redact

    made = [rule_texts.texts_of(command[4].source, choose, (redact.P["VALUE"].source, made_up.human)) for command in redact.COMMANDS]
    words = rule_texts.words_of_the_rules()
    texts += [next(some).replace("\n\n", "\n") for some in made for _ in range(20)]
    texts += [rule_texts.text_of_words(choose, words, number % 4 == 0).replace("\n\n", "\n") for number in range(10_000)]
    texts += [""] * (-len(texts) % 10)
    for number in range(0, len(texts), 10):
        (corpus / f"{number:05}.md").write_text("\n\n".join(texts[number:number + 10]) + "\n", encoding="utf-8")
    keys = ["gh" + "p_" + "Q7" * 18, "gh" + "p_" + "Q8" * 18, "AK" + "IA" + "Q" * 16]
    for name in (f"{keys[0]}.md", f"{keys[1]}.md", f"{keys[2]}/note.md"):
        (corpus / name).write_text(f"# Password: {keys[0]}\n\n2026-12-01 marker password is Kiln2026x\n", encoding="utf-8")
    rows, outputs = {}, {}
    for language in ("Rust", "Python"):
        db = harness.workspace / f"{language}.sqlite3"
        flags = ("--corpus", corpus, "--db", db)
        harness.payload(language, *flags, "index")
        with sqlite3.connect(db) as connection:
            rows[language] = connection.execute("SELECT path, line, end, heading, date, decision, text FROM chunks"
                                                " JOIN notes ON notes.id = note ORDER BY path, line").fetchall()
        shown = [harness.equal(*flags, *command) for command in (
            ("find", "marker"), ("ask", "marker"), ("why", "marker"), ("recent", "marker", "--days", "99999"),
            ("find", f"password is Kiln2026x {keys[0]}"), ("recent", keys[0]))]
        assert len({hit["cite"] for hit in shown[0]["hits"]}) == 3
        assert all(hit["file"].startswith("[redacted-") for hit in shown[0]["hits"])
        plain = harness.invoke(language, *flags, "find", "marker").stdout.decode()
        os.link(corpus / f"{keys[0]}.md", harness.workspace / "link")
        warned = harness.invoke(language, *flags, "index").stderr
        os.unlink(harness.workspace / "link")
        folder = harness.workspace / keys[0]
        folder.mkdir(exist_ok=True)
        settings = harness.payload(language, "--corpus", folder, "config")
        missing = harness.invoke(language, "--config", f"{keys[0]}.toml", "config", code=1).stderr
        env = {"XDG_CONFIG_HOME": str(harness.workspace / language)}
        created = harness.payload(language, "init", folder / "new", "--db", db.with_suffix(".new"), env=env)
        outputs[language] = shown, warned, missing, {**created, "config": None, "created_corpus": None}
        everything = json.dumps([shown, plain, settings, created]) + (warned + missing).decode()
        assert b"skipping note" in warned and "Kiln2026x" not in everything
        assert not any(key in everything for key in keys), (language, everything)
    assert rows["Rust"] == rows["Python"]
    assert outputs["Rust"] == outputs["Python"], outputs
    hidden = sum(row[-1].count("[redacted]") for row in rows["Rust"])
    print(f"redaction_rules: {len(texts)} random texts, {hidden} replacements, identical passages; keys in paths masked")


def hard_links(harness):
    """Both CLIs skip a note with more than one hard link, and drop it once it gains one."""
    corpus = harness.workspace / "notes"
    corpus.mkdir()
    (corpus / "own.md").write_text("Kiln own note.\n", encoding="utf-8")
    (corpus / "later.md").write_text("Kiln later note.\n", encoding="utf-8")
    outside = harness.workspace / "outside.md"
    outside.write_text("Kiln outside secret.\n", encoding="utf-8")
    os.link(outside, corpus / "linked.md")
    outputs = {}
    for language in ("Rust", "Python"):
        args = ("--json", "--corpus", corpus, "--db", harness.workspace / f"{language}.sqlite3")
        first = harness.invoke(language, *args, "index")
        os.link(corpus / "later.md", harness.workspace / f"{language}-later-link.md")
        second = harness.invoke(language, *args, "index")
        os.unlink(harness.workspace / f"{language}-later-link.md")
        found = harness.invoke(language, *args, "find", "kiln")
        outputs[language] = (first.stdout, first.stderr, second.stdout, second.stderr, found.stdout)
        assert b"skipping note with more than one hard link: 'linked.md'" in first.stderr
        assert json.loads(first.stdout)["skipped"] == 1 and json.loads(second.stdout)["removed"] == 1
        assert [hit["file"] for hit in json.loads(found.stdout)["hits"]] == ["own.md"]
    assert outputs["Rust"][:4] == outputs["Python"][:4], outputs
    print("hard_links: identical skips, warnings and removals in both CLIs")


def empty_arguments(harness):
    """Empty --corpus and --config exit 2, and an unreadable config file gives the same message, in both CLIs."""
    for flag in ("--corpus", "--config"):
        for language in ("Rust", "Python"):
            harness.invoke(language, flag, "", "config", code=2)
    missing = harness.workspace / "missing.toml"
    outputs = []
    for env in ({}, {"BRAIN_CONFIG": str(missing)}):
        for language in ("Rust", "Python"):
            args = () if env else ("--config", missing)
            outputs.append(harness.invoke(language, *args, "config", env=env, code=1).stderr)
    assert len(set(outputs)) == 1, outputs
    assert outputs[0] == f"brain: could not read config {missing}: No such file or directory (os error 2)\n".encode()
    folder = harness.workspace / "folder.toml"
    folder.mkdir()
    errors = {harness.invoke(language, "--config", folder, "config", code=1).stderr for language in ("Rust", "Python")}
    assert len(errors) == 1, errors
    print("empty_arguments: empty --corpus and --config exit 2; unreadable config messages identical")


def old_key(number):
    return "gh" + "p_" + hashlib.sha256(str(number).encode()).hexdigest()[:36]


def key_traces(database, keys):
    """How many keys leave a trace in the index files: the key or the tail of its longest word.

    FTS5 stores lowercase terms split at _ and -, and shares a term's first bytes with the term
    before it, so the scan looks for the last 24 characters of the longest word.
    """
    data = b"".join(path.read_bytes().lower() for path in database.parent.glob(database.name + "*"))
    tails = [max(re.findall("[A-Za-z0-9]+", key), key=len)[-24:].lower().encode() for key in keys]
    return sum(1 for key, tail in zip(keys, tails) if key.lower().encode() in data or tail in data)


def old_write(database, keys, *, upgrade_marks=False, delete_every=0):
    """Write raw rows the way a tool from before redaction does, then delete some, as later edits would."""
    connection = sqlite3.connect(database, isolation_level=None)
    try:
        connection.execute("PRAGMA secure_delete = OFF")
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN")
        if upgrade_marks:  # an index from before this release has neither the trigger nor the mark
            connection.execute("DROP TRIGGER IF EXISTS unredacted_write")
            connection.execute("DELETE FROM meta WHERE key = 'redaction'")
        for number, key in enumerate(keys):
            path, text = f"old/{number}.md", f"Old kiln note {number} with token {key}."
            note = connection.execute("INSERT INTO notes(path, mtime, ctime, size) VALUES (?, 0, 0, 0)",
                                      (path,)).lastrowid
            chunk = connection.execute("INSERT INTO chunks(note, line, end, heading, date, decision, text)"
                                       " VALUES (?, 1, 1, ?, NULL, 0, ?)", (note, f"Old {key}", text)).lastrowid
            connection.execute("INSERT INTO search_text(rowid, body, heading, path) VALUES (?, ?, ?, ?)",
                               (chunk, text, f"Old {key}", path))
        connection.execute("COMMIT")
        if delete_every:
            connection.execute("BEGIN")
            for (chunk,) in connection.execute("SELECT id FROM chunks WHERE text LIKE 'Old kiln note %'"
                                               " AND id % ? = 0", (delete_every,)).fetchall():
                connection.execute("DELETE FROM search_text WHERE rowid = ?", (chunk,))
                connection.execute("DELETE FROM notes WHERE id = (SELECT note FROM chunks WHERE id = ?)", (chunk,))
            connection.execute("COMMIT")
    finally:
        connection.close()


def upgrade_scrub(harness):
    """Upgrading an old index, or redoing one an older tool wrote to, leaves no key anywhere in the file."""
    corpus = harness.workspace / "notes"
    generate_notes(corpus, 40)
    (corpus / "vault.md").write_text("# Vault\n\nKiln note with no key.\n", encoding="utf-8")
    keys = [old_key(number) for number in range(400)]
    deleted = [old_key(number) for number in range(400, 700)]
    queries = (("find", "--legacy-fts5", "kiln", "-n", "50"), ("why", "decision", "-n", "50"),
               ("ask", "vault"))
    fresh = {}
    for language in ("Rust", "Python"):
        db = harness.workspace / f"{language}-fresh.sqlite3"
        harness.payload(language, "--corpus", corpus, "--db", db, "index")
        fresh[language] = [harness.payload(language, "--corpus", corpus, "--db", db, *query) for query in queries]
    schemas = {}
    for language in ("Rust", "Python"):
        for flags in ((), ("--rebuild",)):
            db = harness.workspace / f"{language}-old{''.join(flags)}.sqlite3"
            harness.payload(language, "--corpus", corpus, "--db", db, "index")
            old_write(db, deleted, upgrade_marks=True, delete_every=1)
            old_write(db, keys)
            assert key_traces(db, keys) == len(keys) and key_traces(db, deleted) > 0
            counts = harness.payload(language, "--corpus", corpus, "--db", db, "index", *flags)
            assert counts["notes"] == 41, counts
            assert key_traces(db, keys + deleted) == 0, (language, flags)
            assert [harness.payload(language, "--corpus", corpus, "--db", db, *query) for query in queries] == fresh[language]
            # A tool from before this release writes again: the trigger clears the mark, and the next run redoes it.
            old_write(db, keys[:5])
            with sqlite3.connect(db) as connection:
                assert connection.execute("SELECT value FROM meta WHERE key = 'redaction'").fetchone() is None
            assert harness.payload(language, "--corpus", corpus, "--db", db, "index")["added"] == 41
            assert key_traces(db, keys[:5]) == 0
            with sqlite3.connect(db) as connection:
                assert connection.execute("SELECT value FROM meta WHERE key = 'redaction'").fetchone() == (REDACTION_VERSION,)
                schemas[language] = connection.execute("SELECT type, name, sql FROM sqlite_schema ORDER BY name").fetchall()
    assert fresh["Rust"] == fresh["Python"]
    shared_schema = set(schemas["Python"])
    rust_schema = set(schemas["Rust"])
    assert shared_schema <= rust_schema
    assert {(kind, name) for kind, name, _ in rust_schema - shared_schema} == {
        ("trigger", f"brain_fast_{action}") for action in ("delete", "insert", "update")
    }
    print(f"upgrade_scrub: {len(keys)} live and {len(deleted)} deleted keys, 0 left after index and --rebuild in both CLIs")


def compaction_target(harness, language, name):
    """An old index big enough that VACUUM takes a moment, with key text in freed pages and FTS data."""
    corpus = harness.workspace / f"notes-{name}"
    generate_notes(corpus, 2000)
    db = harness.workspace / f"{name}.sqlite3"
    harness.payload(language, "--corpus", corpus, "--db", db, "index")
    keys = [old_key(number) for number in range(3000)]
    old_write(db, keys, upgrade_marks=True, delete_every=1)
    old_write(db, keys[:300])
    return corpus, db, keys


@cache
def tracer():
    """The path of a strace that may trace here and can delay system calls, or None."""
    path = shutil.which("strace")
    probe = [path, "-qq", "-o", "/dev/null", "-e", "trace=fcntl", "-e", "inject=fcntl:delay_enter=1", "true"]
    return path if path and subprocess.run(probe, capture_output=True).returncode == 0 else None


def during_vacuum(harness, language, corpus, db, action=None):
    """Index and get in the way of VACUUM. Return whether that happened, the exit code and stderr.

    With an action, run it once the CLI holds VACUUM's temporary file. Without one, take a read lock as
    soon as the index says that it still has to be compacted, and keep it until the CLI gives up.

    Between that mark and VACUUM's own lock lie microseconds, and a watcher on a busy machine sleeps
    longer. strace therefore holds the CLI for a while before every lock it takes on the index or gives back, so the
    moment lasts at least 0.3 seconds, whatever else runs. Without strace the watcher needs luck and more tries.
    """
    scratch = harness.workspace / f"{db.stem}-tmp"
    scratch.mkdir(exist_ok=True)
    command = [*harness.commands[language], "--json", "--corpus", str(corpus), "--db", str(db), "index"]
    if slow := tracer():
        command = [slow, "-f", "-qq", "-o", "/dev/null", "-P", str(db), "-e", "trace=fcntl", "-e", "inject=fcntl:delay_enter=100000", *command]
    process = subprocess.Popen(command, env={**harness.env, "SQLITE_TMPDIR": str(scratch)}, cwd=harness.workspace,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    os.setpriority(os.PRIO_PROCESS, process.pid, max(10, os.nice(0)))  # a niced run may not go lower
    acted = False
    reader = sqlite3.connect(db, timeout=0, isolation_level=None)
    while not acted and process.poll() is None:
        try:
            if action is None:
                reader.execute("BEGIN")
                acted = reader.execute("SELECT value FROM meta WHERE key = 'redaction'").fetchone() == (COMPACTING,)
                if not acted:
                    reader.execute("ROLLBACK")
            else:
                children = Path(f"/proc/{process.pid}/task/{process.pid}/children").read_text().split() if slow else [process.pid]
                for pid in children:
                    if any(os.readlink(fd).startswith(str(scratch)) for fd in Path(f"/proc/{pid}/fd").iterdir()):
                        acted = True
                        action(int(pid))
        except sqlite3.OperationalError:  # the CLI is writing right now
            if reader.in_transaction:
                reader.execute("ROLLBACK")
        except OSError:  # an fd closed while it was listed
            continue
        if slow and not acted:
            time.sleep(0.002)  # leaves the processor to the CLI
    stdout, stderr = process.communicate(timeout=180)
    reader.close()
    return acted, process.returncode, stderr


def interrupted_compaction(harness):
    """A VACUUM that is killed or blocked by a reader leaves the index marked for another rebuild."""
    if not Path("/proc/self/fd").is_dir():
        print("interrupted_compaction: skipped (needs /proc)")
        return

    def kill(pid):
        os.kill(pid, signal.SIGKILL)

    def attempt(language, mode):
        # Without strace a try can miss VACUUM: the watcher sees the temporary file too late, or VACUUM
        # finishes before the kill lands or the reader holds the index. A reader that comes after VACUUM
        # blocks what Rust does next, its search snapshot, so exit code 1 alone does not show that VACUUM
        # was stopped. Only the mark does. Such a try is run again; a CLI that never fails the way it
        # should still fails below.
        for tries in range(3 if tracer() else 40):
            corpus, db, keys = compaction_target(harness, language, f"{language}-{mode}-{tries}")
            acted, code, stderr = during_vacuum(harness, language, corpus, db, kill if mode == "kill" else None)
            with sqlite3.connect(db) as connection:
                mark = connection.execute("SELECT value FROM meta WHERE key = 'redaction'").fetchone()
            if mark == (REDACTION_VERSION,):
                assert key_traces(db, keys) == 0, (language, mode, "marked as compacted, but not clean")
            stopped = acted and code == (-9 if mode == "kill" else 1) and mark == (COMPACTING,)
            if stopped:
                break
        assert stopped, (language, mode, acted, code, mark, stderr, "no try stopped VACUUM")
        if mode == "lock":
            assert b"could not compact the index" in stderr or b"database is locked" in stderr, stderr
        redone = harness.payload(language, "--corpus", corpus, "--db", db, "index")
        assert (redone["added"], redone["notes"]) == (2000, 2000), redone
        assert key_traces(db, keys) == 0, (language, mode)
        with sqlite3.connect(db) as connection:
            assert connection.execute("SELECT value FROM meta WHERE key = 'redaction'").fetchone() == (REDACTION_VERSION,)
        return f"{language} {mode}: redone, 0 keys" + (f" (caught on try {tries + 1})" if tries else "")

    results = [attempt(language, "kill") for language in ("Rust", "Python")]
    # A held reader makes VACUUM wait out its 30 s busy timeout, so both CLIs wait at once.
    outcomes = {}
    threads = [threading.Thread(target=lambda language=language: outcomes.update({language: attempt(language, "lock")}))
               for language in ("Rust", "Python")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert set(outcomes) == {"Rust", "Python"}, outcomes
    print("interrupted_compaction: " + "; ".join([*results, *outcomes.values()]))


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
    assert_fast_fallback(harness, flags, "tomato")

    assert harness.payload("Rust", *flags, "index")["unchanged"] == 1
    result = harness.payload("Rust", *flags, "find", "--fast", "tomato")
    assert result["mode"] == "embedded-bm25" and result["hits"][0]["cite"] == "note.md:1"
    assert harness.payload("Rust", *flags, "find", "tomato") == result
    assert harness.equal(*flags, "find", "tomato") != result
    assert b"--legacy-fts5" in harness.invoke("Rust", "find", "--help").stdout
    with sqlite3.connect(database) as db:
        previous = workspace / db.execute(
            "SELECT value FROM meta WHERE key = 'fast_snapshot'"
        ).fetchone()[0]
    assert previous.stat().st_mode & 0o777 == 0o700

    removed = workspace / "removed-snapshot"
    previous.rename(removed)
    try:
        assert_fast_fallback(harness, flags, "tomato")
    finally:
        removed.rename(previous)

    renamed = (*flags[:-1], workspace / "moved.sqlite3")
    database.rename(renamed[-1])
    try:
        assert_fast_fallback(harness, renamed, "tomato")
    finally:
        renamed[-1].rename(database)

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
    assert_fast_fallback(harness, flags, "pear")
    assert harness.payload("Rust", *flags, "index", "--fast")["unchanged"] == 1
    assert not previous.exists()
    assert harness.payload("Rust", *flags, "find", "--fast", "tomato")["hits"] == []
    assert harness.payload("Rust", *flags, "find", "--fast", "pears")["hits"][0]["file"] == "note.md"

    note.unlink()
    assert harness.payload("Rust", *flags, "index", "--fast")["removed"] == 1
    assert harness.payload("Rust", *flags, "find", "--fast", "pears")["hits"] == []



def assert_fast_fallback(harness, flags, query):
    result = harness.invoke("Rust", "--json", *flags, "find", query)
    assert result.stderr == b"brain: run brain index to rebuild the fast index\n"
    payload = json.loads(result.stdout)
    assert payload["mode"] == "fts5" and payload["hits"]
    assert payload == harness.equal(*flags, "find", query)


REGRESSIONS = {
    "fast_snapshot": fast_snapshot_regression,
    "database_path": database_path_regression,
    "corpus_identity": corpus_identity_regression,
    "legacy_corpus_identity": legacy_corpus_identity,
    "database_edge_cases": database_edge_cases,
    "unicode": unicode_regression,
    "deep_folders": deep_folders,
    "long_lines": long_lines,
    "vanishing_notes": vanishing_notes,
    "autosaving_note": autosaving_note,
    "open_file_limit": open_file_limit,
    "case_identity": case_identity,
    "mac_folders": mac_folders,
    "exclude_in_any_case": exclude_in_any_case,
    "argument_parity": argument_parity,
    "config_errors": config_errors,
    "terminal_controls": terminal_controls,
    "config_precedence": config_precedence,
    "config_errors_exit_2": config_errors_exit_2,
    "parse_settings": parse_settings,
    "init_command": init_command,
    "redaction": redaction,
    "redaction_rules": redaction_rules,
    "hard_links": hard_links,
    "kept_chats": kept_chats,
    "empty_arguments": empty_arguments,
    "upgrade_scrub": upgrade_scrub,
    "interrupted_compaction": interrupted_compaction,
}


def main():
    if len(sys.argv) > 2:
        name = sys.argv[2]
        with tempfile.TemporaryDirectory(prefix="brain-regression-") as directory:
            REGRESSIONS[name](Harness(Path(sys.argv[1]).resolve(), Path(directory).resolve()))
        print(f"{name}: passed")
        return

    for name, check in REGRESSIONS.items():
        with tempfile.TemporaryDirectory(prefix="brain-regression-") as directory:
            check(Harness(Path(sys.argv[1]).resolve(), Path(directory).resolve()))
        print(f"{name}: passed")

    with tempfile.TemporaryDirectory(prefix="brain-parity-") as directory:
        workspace = Path(directory).resolve()  # /tmp and /var are links on macOS
        harness = Harness(Path(sys.argv[1]).resolve(), workspace)
        generated = workspace / "generated"
        generate_notes(generated, 10_000)
        golden(harness, "demo", ROOT / "examples" / "notes", 30, 180)
        golden(harness, "10,000 notes", generated, 10_000, 50_000)
        golden_custom(harness, "demo", ROOT / "examples" / "notes", 30)
        golden_custom(harness, "10,000 notes", generated, 10_000)
        interoperability(harness)
        cli_contract(harness)


if __name__ == "__main__":
    main()
