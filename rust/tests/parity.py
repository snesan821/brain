"""Compare the Rust binary to the Python CLI from the same checkout."""

import json
import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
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
        "removed": 1, "unchanged": 1, "skipped": int(os.name == "posix"), "skipped_folders": 0,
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
    depth = 25_000  # deeper than the 8 MiB main-thread stack allowed a recursive walk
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
        expected = harness.payload("Python", *flags["Python"], "find", "marker")
        assert harness.payload("Rust", *flags["Rust"], "find", "marker") == expected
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
    corpus = harness.workspace / "notes"
    corpus.mkdir()
    for number in range(300):
        (corpus / f"stable-{number:03}.md").write_text(f"Stable note {number}.\n", encoding="utf-8")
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

    threads = [threading.Thread(target=target, daemon=True) for target in (vanish, rewrite)]
    for thread in threads:
        thread.start()
    skipped = {"Rust": 0, "Python": 0}
    try:
        for run in range(80):
            for language in ("Rust", "Python"):
                db = harness.workspace / f"{language}-{run}.sqlite3"
                output = harness.invoke(language, "--json", "index", "--corpus", corpus, "--db", db)
                payload = json.loads(output.stdout)
                assert payload["notes"] >= 300, payload
                skipped[language] += payload["skipped"]
                counted = payload["skipped"] + payload["skipped_folders"]
                assert counted == output.stderr.count(b"warning: skipping "), output.stderr
                db.unlink()
            if run >= 4 and all(skipped.values()):
                break
    finally:
        stop.set()
        for thread in threads:
            thread.join()
    assert all(skipped.values()), skipped
    print(f"vanishing_notes: every run exited 0; skipped notes {skipped}")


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


REGRESSIONS = {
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
    "argument_parity": argument_parity,
    "config_errors": config_errors,
    "terminal_controls": terminal_controls,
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
