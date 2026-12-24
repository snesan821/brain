"""Regression tests for deep folders, long lines, notes that change during indexing,
path identity, argument parsing, configuration errors, and terminal output."""

import errno
import itertools
import os
import random
import re
import resource
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from brain_cli import cli, markdown, settings, store
from brain_cli.settings import Settings

ROOT = Path(__file__).resolve().parents[1]
# The original patterns, kept as the reference for the linear-time scanners.
HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")
LINK = re.compile(r"\[\[([^\]\n|]+)(?:\|[^\]\n]*)?\]\]|(?<!!)\[[^\]\n]+\]\(([^)\n]+)\)")


def run_cli(tmp_path, *args, timeout=60):
    env = {key: value for key, value in os.environ.items() if not key.startswith("BRAIN_")}
    env.update(PYTHONPATH=str(ROOT / "src"), XDG_DATA_HOME=str(tmp_path / "data"))
    return subprocess.run([sys.executable, "-m", "brain_cli", *map(str, args)], cwd=tmp_path, env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=timeout)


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


@pytest.fixture
def open_files():
    """Allow one open folder handle per level of a deep tree."""
    resource = pytest.importorskip("resource")
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    wanted = 4096 if hard == resource.RLIM_INFINITY else min(hard, 4096)
    if soft < wanted:
        resource.setrlimit(resource.RLIMIT_NOFILE, (wanted, hard))
    yield max(soft, wanted)
    resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))


def test_deep_folders_index_without_recursion(tmp_path, open_files):
    depth = 3000
    if open_files < depth + 64:
        pytest.skip("needs one open file per folder level")
    corpus = tmp_path / "notes"
    corpus.mkdir()
    make_chain(corpus, depth, {0: "Root note.\n", 700: "Middle note.\n", depth: "Bottom note.\n"})
    try:
        counts = store.index(Settings(corpus, tmp_path / "index.sqlite3"))
        assert (counts["notes"], counts["skipped"]) == (3, 0)
        with store.database(Settings(corpus, tmp_path / "index.sqlite3")) as db:
            paths = [row[0] for row in db.execute("SELECT path FROM notes ORDER BY id")]
        assert paths == ["note.md", "d/" * 700 + "note.md", "d/" * depth + "note.md"]
    finally:
        remove_chain(corpus, depth)


def test_tree_deeper_than_the_open_file_limit_counts_a_skipped_folder(tmp_path, open_files):
    resource = pytest.importorskip("resource")
    depth = 3000
    if open_files < depth + 64:
        pytest.skip("needs one open file per folder level to build the tree")
    corpus = tmp_path / "notes"
    corpus.mkdir()
    make_chain(corpus, depth, {0: "Root note.\n", 100: "Shallow note.\n", depth: "Bottom note.\n"})
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    settings_ = Settings(corpus, tmp_path / "index.sqlite3")
    try:
        resource.setrlimit(resource.RLIMIT_NOFILE, (256, hard))
        counts = store.index(settings_)
        again = store.index(settings_)
    finally:
        resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))
        remove_chain(corpus, depth)
    assert (counts["notes"], counts["skipped"], counts["skipped_folders"]) == (2, 0, 1), counts
    assert (again["unchanged"], again["skipped_folders"]) == (2, 1), again


def old_heading(line):
    match = HEADING.match(line)
    return None if match is None else (match[1], match[2])


def old_links(line):
    return [(match[1] or match[2]).strip() for match in LINK.finditer(line)]


def test_heading_and_link_scanners_match_the_original_patterns():
    lines = itertools.chain(
        ("".join(chars) for length in range(8) for chars in itertools.product(" \t#a", repeat=length)),
        ("".join(chars) for length in range(6) for chars in itertools.product("[]()|!a ", repeat=length)),
    )
    generator = random.Random(1204)
    alphabets = (" \t#a\xe9\x0b", "[]()|!a \t#\xe9")
    samples = ("".join(generator.choice(alphabets[i % 2]) for _ in range(generator.randrange(40)))
               for i in range(40_000))
    for line in itertools.chain(lines, samples):
        assert markdown.heading(line) == old_heading(line), repr(line)
        assert list(markdown.link_targets(line)) == old_links(line), repr(line)


def test_long_malformed_lines_index_in_linear_time(tmp_path):
    corpus = tmp_path / "notes"
    corpus.mkdir()
    (corpus / "brackets.md").write_text("Before.\n" + "[[" * (8 << 20) + "\nAfter [[kept]].\n")
    (corpus / "heading.md").write_text("# a" + " " * 40_000 + "b\n\nBody text.\n")
    (corpus / "pairs.md").write_text("[]" * (2 << 20) + "[x" * (2 << 20) + "]] [y](z)\n")
    started = resource.getrusage(resource.RUSAGE_CHILDREN).ru_utime  # its own work, not what else the machine does
    process = run_cli(tmp_path, "index", "--json", "--corpus", corpus, timeout=300)
    elapsed = resource.getrusage(resource.RUSAGE_CHILDREN).ru_utime - started
    assert process.returncode == 0, process.stderr
    assert '"notes": 3' in process.stdout
    assert elapsed < 10, elapsed  # quadratic patterns took minutes; about 0.5 s on the reference host
    stats = run_cli(tmp_path, "stats", "--json", "--corpus", corpus)
    assert '"links": 2' in stats.stdout, stats.stdout


@pytest.fixture
def vanishing(monkeypatch):
    """Run an action just before the indexer opens a matching name."""
    actions = {}
    real_open = os.open

    def patched(path, flags, mode=0o777, *, dir_fd=None):
        action = actions.pop(path, None) if dir_fd is not None else None
        if action:
            action()
        return real_open(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "open", patched)
    monkeypatch.setattr(os, "supports_dir_fd", os.supports_dir_fd | {patched})
    return actions


def matches(settings_, word):
    with store.database(settings_) as db:
        return [row[0] for row in db.execute(
            "SELECT path FROM search_text WHERE search_text MATCH ? ORDER BY path", (word,))]


def test_note_that_vanishes_mid_index_is_removed(tmp_path, vanishing, capsys):
    corpus = tmp_path / "notes"
    corpus.mkdir()
    (corpus / "keep.md").write_text("Stable alpha.\n")
    gone = corpus / "gone.md"
    gone.write_text("Vanishing beta.\n")
    settings_ = Settings(corpus, tmp_path / "index.sqlite3")
    assert store.index(settings_)["notes"] == 2
    gone.write_text("Vanishing beta, edited.\n")
    vanishing["gone.md"] = gone.unlink
    counts = store.index(settings_)
    assert (counts["notes"], counts["removed"], counts["skipped"]) == (1, 1, 0)
    assert "note vanished during indexing: 'gone.md'" in capsys.readouterr().err
    assert not matches(settings_, "beta")


def test_note_that_changes_mid_index_keeps_its_previous_entry(tmp_path, vanishing, capsys):
    corpus = tmp_path / "notes"
    corpus.mkdir()
    edited = corpus / "edited.md"
    edited.write_text("Original gamma.\n")
    settings_ = Settings(corpus, tmp_path / "index.sqlite3")
    assert store.index(settings_)["added"] == 1
    edited.write_text("Original gamma.\nSaved delta.\n")
    vanishing["edited.md"] = lambda: edited.write_text("Original gamma.\nSaved delta.\nAutosaved epsilon.\n")
    counts = store.index(settings_)
    assert (counts["notes"], counts["skipped"], counts["updated"], counts["removed"]) == (1, 1, 0, 0)
    assert "skipping note that changed during indexing; run brain index again: 'edited.md'" in capsys.readouterr().err
    # The previous entry stays searchable, and nothing from the changing note is indexed.
    assert matches(settings_, "gamma") == ["edited.md"] and not matches(settings_, "delta")
    # The next run indexes the settled note.
    assert store.index(settings_)["updated"] == 1 and matches(settings_, "epsilon") == ["edited.md"]


def test_note_that_vanishes_and_reappears_mid_index_keeps_its_previous_entry(tmp_path, monkeypatch, capsys):
    corpus = tmp_path / "notes"
    corpus.mkdir()
    note = corpus / "flicker.md"
    note.write_text("Steady theta.\n")
    settings_ = Settings(corpus, tmp_path / "index.sqlite3")
    store.index(settings_)
    note.write_text("Steady theta, saved again.\n")
    real_open = os.open

    def gap(path, flags, mode=0o777, *, dir_fd=None):
        # A save that deletes the note and writes it again is caught between the two steps.
        if path == "flicker.md" and dir_fd is not None:
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), path)
        return real_open(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "open", gap)
    monkeypatch.setattr(os, "supports_dir_fd", os.supports_dir_fd | {gap})
    counts = store.index(settings_)
    monkeypatch.undo()
    assert (counts["notes"], counts["skipped"], counts["removed"]) == (1, 1, 0)
    assert "note that changed during indexing" in capsys.readouterr().err
    assert matches(settings_, "theta") == ["flicker.md"]


def test_folder_that_vanishes_mid_index_is_removed(tmp_path, vanishing, capsys):
    corpus = tmp_path / "notes"
    (corpus / "sub").mkdir(parents=True)
    (corpus / "top.md").write_text("Top epsilon.\n")
    (corpus / "sub" / "inner.md").write_text("Inner zeta.\n")
    settings_ = Settings(corpus, tmp_path / "index.sqlite3")
    assert store.index(settings_)["notes"] == 2
    (corpus / "top.md").write_text("Top epsilon edited.\n")
    vanishing["sub"] = lambda: shutil.rmtree(corpus / "sub")
    counts = store.index(settings_)
    assert (counts["notes"], counts["removed"], counts["updated"], counts["skipped_folders"]) == (1, 1, 1, 0)
    assert "folder vanished during indexing: 'sub'" in capsys.readouterr().err


def test_folder_that_changes_mid_index_keeps_its_notes_entries(tmp_path, vanishing, capsys):
    corpus = tmp_path / "notes"
    (corpus / "sub").mkdir(parents=True)
    (corpus / "top.md").write_text("Top epsilon.\n")
    (corpus / "sub" / "inner.md").write_text("Inner zeta.\n")
    settings_ = Settings(corpus, tmp_path / "index.sqlite3")
    assert store.index(settings_)["notes"] == 2

    def replace_folder():
        (corpus / "sub").rename(tmp_path / "moved")
        (corpus / "sub").mkdir()

    vanishing["sub"] = replace_folder
    counts = store.index(settings_)
    assert (counts["notes"], counts["removed"], counts["skipped_folders"]) == (2, 0, 1)
    assert "skipping folder that changed during indexing: 'sub'" in capsys.readouterr().err
    assert matches(settings_, "zeta") == ["sub/inner.md"]


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="needs a non-root user")
def test_unreadable_folder_is_counted_and_its_notes_dropped(tmp_path, capsys):
    corpus = tmp_path / "notes"
    locked = corpus / "locked"
    locked.mkdir(parents=True)
    (corpus / "top.md").write_text("Top eta.\n")
    (locked / "inner.md").write_text("Inner iota.\n")
    settings_ = Settings(corpus, tmp_path / "index.sqlite3")
    assert store.index(settings_)["notes"] == 2
    locked.chmod(0)
    try:
        counts = store.index(settings_)
    finally:
        locked.chmod(0o700)
    assert (counts["notes"], counts["removed"], counts["skipped_folders"]) == (1, 1, 1)
    assert "skipping unreadable folder 'locked': Permission denied" in capsys.readouterr().err


def test_case_insensitive_volume_gives_one_corpus_identity(tmp_path, monkeypatch):
    """Simulate macOS: realpath spells existing components as stored on disk."""

    def stored_spelling(path):
        path = Path(os.path.abspath(path))
        current = Path(path.anchor)
        for part in path.parts[1:]:
            names = os.listdir(current)
            match = part if part in names else next((n for n in names if n.lower() == part.lower()), None)
            if match is None:
                return None
            current /= match
        return current

    (tmp_path / "Notes").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    for name in ("BRAIN_CONFIG", "BRAIN_CORPUS", "BRAIN_DB"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(settings, "system_path", stored_spelling, raising=False)
    typed, stored = (settings.resolve_settings(SimpleNamespace(corpus=name)) for name in ("notes", "Notes"))
    assert typed.corpus == stored.corpus == tmp_path.resolve() / "Notes"
    assert typed.database == stored.database and typed.private


def test_system_path_is_only_used_on_macos(tmp_path):
    assert (settings.system_path(tmp_path) is None) == (sys.platform != "darwin")


@pytest.mark.parametrize("token, code", [
    ("-.5", 2), ("-1e5", 0), ("-1.", 0), ("-1.5e3", 0), ("-\N{ARABIC-INDIC DIGIT ONE}", 2), ("-5\n", 2),
    ("-1_000", 2), ("-42", 0),
])
def test_dash_numbers_follow_the_rust_rule(tmp_path, token, code):
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "a.md").write_text("alpha 5\n")
    assert run_cli(tmp_path, "index").returncode == 0
    assert run_cli(tmp_path, "find", token).returncode == code


def test_counts_beyond_the_int_digit_limit(tmp_path):
    (tmp_path / "notes").mkdir()
    assert run_cli(tmp_path, "index").returncode == 0
    for days, code in (("9" * 4500, 0), ("0" * 4500 + "7", 0), ("-" + "0" * 4500, 0), ("-" + "1" * 4500, 2)):
        assert run_cli(tmp_path, "recent", "--days", days).returncode == code, days[:8]
    assert run_cli(tmp_path, "find", "x", "--limit", "0" * 4500 + "5").returncode == 0
    assert run_cli(tmp_path, "find", "x", "--limit", "9" * 4500).returncode == 2
    assert cli.count("0" * 4500 + "\N{ARABIC-INDIC DIGIT THREE}") == 3


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symbolic links")
def test_configuration_errors_are_clean(tmp_path):
    (tmp_path / "loop").symlink_to(tmp_path / "loop")
    binary = tmp_path / "binary.toml"
    binary.write_bytes(b"\xff\xfe[brain]\n")
    nested = tmp_path / "nested.toml"
    nested.write_text("value = " + "[" * 50_000 + "]" * 50_000 + "\n")
    for args in (("index", "--corpus", "loop"), ("index", "--config", "loop"),
                 ("stats", "--config", binary), ("stats", "--config", nested)):
        process = run_cli(tmp_path, *args)
        assert process.returncode == 1 and process.stderr.startswith("brain: "), (args, process.stderr)
        assert "Traceback" not in process.stderr, process.stderr
    assert f"invalid TOML in {binary}" in run_cli(tmp_path, "stats", "--config", binary).stderr
    assert f"invalid TOML in {nested}" in run_cli(tmp_path, "stats", "--config", nested).stderr


def test_human_output_escapes_terminal_controls(tmp_path):
    corpus = tmp_path / "notes"
    corpus.mkdir()
    (corpus / "\x1b[31mred.md").write_text("Alert \x1b]0;title\x07 text\twith tab\nsecond line\n")
    assert run_cli(tmp_path, "index").returncode == 0
    output = run_cli(tmp_path, "find", "alert").stdout
    assert output == "\\x1b[31mred.md:1\nAlert \\x1b]0;title\\x07 text\twith tab\nsecond line\n\n"
    assert cli.line("a\nb\x9b") == "a\\x0ab\\x9b" and cli.text("a\nb\tc\x7f") == "a\nb\tc\\x7f"
    rtl, isolate, close = "\N{RIGHT-TO-LEFT OVERRIDE}", "\N{RIGHT-TO-LEFT ISOLATE}", "\N{POP DIRECTIONAL ISOLATE}"
    assert cli.line(f"invoice{rtl}fdp.md") == "invoice\\u%04xfdp.md" % ord(rtl)
    assert cli.text(f"a{isolate}b{close}\n") == "a\\u%04xb\\u%04x\n" % (ord(isolate), ord(close))
    # Directional marks in right-to-left text print unchanged.
    arabic = ("\N{ARABIC LETTER ALEF}\N{ARABIC LETTER LAM}\N{ARABIC LETTER SEEN}\N{ARABIC LETTER LAM}"
              "\N{ARABIC LETTER ALEF}\N{ARABIC LETTER MEEM}\N{RIGHT-TO-LEFT MARK} (2026)"
              "\N{ARABIC LETTER MARK} \N{LEFT-TO-RIGHT MARK}")
    assert cli.line(arabic) == arabic and cli.text(f"{arabic}\n") == f"{arabic}\n"
