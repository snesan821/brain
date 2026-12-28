"""Keys are redacted before indexing, so hits and the index file never hold them; hard-linked notes are skipped."""

import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import pytest

from brain_cli import cli, commands, notefiles, recall, redact, store
from brain_cli.redact import key_shaped, redact_lines, redact_path, redact_text
from brain_cli.settings import BrainError, Settings

# Fake keys are assembled at run time so the source holds no key-shaped text.
KEYS = ("gh" + "p_" + "Q7" * 18, "AK" + "IA" + "Q" * 16, "sk-" + "proj-" + "a1B2" * 6, "xo" + "xb-" + "1234567890ab")
BEGIN = "-----" + "BEGIN" + " RSA PRIVATE KEY-----"
END = "-----" + "END" + " RSA PRIVATE KEY-----"
# Built with replace() so compiled test files do not hold key-block text either.
PGP_BEGIN = BEGIN.replace("RSA PRIVATE KEY", "PGP PRIVATE KEY BLOCK")
PGP_END = END.replace("RSA PRIVATE KEY", "PGP PRIVATE KEY BLOCK")


@pytest.fixture
def vault(tmp_path):
    corpus = tmp_path / "notes"
    corpus.mkdir()
    lines = [f"# Vault {KEYS[0]}", "", f"kiln uses {KEYS[1]} and {KEYS[2]}.", f"Decision: kiln {KEYS[3]}", "",
             "Kiln key below.", BEGIN, *[f"MIIE{number:04}kiln" for number in range(40)], END, "kiln after"]
    (corpus / "vault.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    settings = Settings(corpus.resolve(), tmp_path / "index.sqlite3")
    store.index(settings)
    return settings


def test_hits_and_the_index_file_hold_no_keys(vault):
    payloads = [commands.find(vault, "kiln", limit=50), commands.why(vault, "kiln", limit=50),
                commands.ask(vault, "vault kiln"), commands.recent(vault, "kiln", 100_000, 50)]
    text = json.dumps(payloads)
    assert "[redacted]" in text and len(payloads[0]["hits"]) >= 3
    for secret in (*KEYS, "MIIE0"):
        assert secret not in text
    data = vault.database.read_bytes().lower()
    assert not any(secret.lower().encode() in data for secret in (*KEYS, "MIIE0"))


def test_older_indexes_are_refused_and_rebuilt_by_index(vault):
    with sqlite3.connect(vault.database) as connection:
        connection.execute("DELETE FROM meta WHERE key = 'redaction'")
        connection.execute("UPDATE chunks SET text = text || ' ' || ?", (KEYS[0],))
    with pytest.raises(BrainError, match="run brain index"):
        commands.find(vault, "kiln", limit=50)
    counts = store.index(vault)
    assert (counts["added"], counts["unchanged"]) == (1, 0)
    assert KEYS[0].lower().encode() not in vault.database.read_bytes().lower()
    assert store.index(vault)["unchanged"] == 1


def test_hard_linked_notes_are_skipped_and_dropped(tmp_path, capsys):
    corpus = tmp_path / "notes"
    corpus.mkdir()
    (corpus / "own.md").write_text("Kiln own note.\n", encoding="utf-8")
    (tmp_path / "secret.md").write_text("Kiln outside secret.\n", encoding="utf-8")
    os.link(tmp_path / "secret.md", corpus / "linked.md")
    settings = Settings(corpus.resolve(), tmp_path / "index.sqlite3")
    counts = store.index(settings)
    assert (counts["notes"], counts["skipped"]) == (1, 1)
    assert "skipping note with more than one hard link: 'linked.md'" in capsys.readouterr().err
    os.link(corpus / "own.md", tmp_path / "own-link.md")
    counts = store.index(settings)
    assert (counts["removed"], counts["notes"], counts["skipped"]) == (1, 0, 2)
    assert commands.find(settings, "kiln")["hits"] == []


def old_key(number):
    return "gh" + "p_" + hashlib.sha256(str(number).encode()).hexdigest()[:36]


def traces(database, keys):
    """How many keys leave a trace in the file: the key itself or the tail of its longest word.

    FTS5 stores lowercase terms split at _ and -, and shares a term's first bytes with the term
    before it, so the scan looks for the last 24 characters of the longest word.
    """
    data = b"".join(path.read_bytes().lower() for path in database.parent.glob(database.name + "*"))
    tails = [max(re.findall("[A-Za-z0-9]+", key), key=len)[-24:].lower().encode() for key in keys]
    return sum(1 for key, tail in zip(keys, tails) if key.lower().encode() in data or tail in data)


def old_write(database, keys, *, upgrade_marks=False, delete_every=0):
    """Write raw rows the way a tool from before redaction does, then delete some, as later edits would."""
    with closing(sqlite3.connect(database, isolation_level=None)) as connection:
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


QUERIES = ("kiln", "vault", "key below", "after", "decision")


def answers(settings):
    return [json.dumps([commands.find(settings, query, limit=50), commands.why(settings, query, limit=50)])
            for query in QUERIES]


@pytest.mark.parametrize("count", [3, 400])
def test_upgrading_an_old_index_leaves_no_key_in_the_file(vault, tmp_path, count):
    fresh = Settings(vault.corpus, tmp_path / "fresh.sqlite3")
    store.index(fresh)
    keys = [old_key(number) for number in range(count)]
    deleted = [old_key(number) for number in range(count, count + 300)]
    old_write(vault.database, deleted, upgrade_marks=True, delete_every=1)
    old_write(vault.database, keys)
    assert traces(vault.database, keys) == count and traces(vault.database, deleted) > 0
    counts = store.index(vault)
    assert (counts["added"], counts["notes"]) == (1, 1)
    assert traces(vault.database, keys + deleted) == 0
    assert answers(vault) == answers(fresh)


def test_a_write_by_an_older_tool_after_the_upgrade_is_redone(vault):
    with closing(sqlite3.connect(vault.database)) as connection:
        assert connection.execute("SELECT value FROM meta WHERE key = 'redaction'").fetchone() == (store.REDACTION_VERSION,)
    keys = [old_key(number) for number in range(5)]
    old_write(vault.database, keys)
    with closing(sqlite3.connect(vault.database)) as connection:
        assert connection.execute("SELECT value FROM meta WHERE key = 'redaction'").fetchone() is None
    with pytest.raises(BrainError, match="run brain index"):
        commands.find(vault, "kiln", limit=50)
    assert store.index(vault)["added"] == 1 and traces(vault.database, keys) == 0
    with closing(sqlite3.connect(vault.database)) as connection:
        assert connection.execute("SELECT value FROM meta WHERE key = 'redaction'").fetchone() == (store.REDACTION_VERSION,)
    assert store.index(vault)["unchanged"] == 1


HOLD_READ_LOCK = (
    "import sqlite3, sys, time\n"
    "connection = sqlite3.connect(sys.argv[1], isolation_level=None)\n"
    "connection.execute('BEGIN')\n"
    "connection.execute('SELECT count(*) FROM meta').fetchone()\n"
    "print('held', flush=True)\n"
    "time.sleep(120)\n"
)


def test_a_compaction_blocked_by_a_reader_is_redone(vault, monkeypatch):
    keys = [old_key(number) for number in range(200)]
    old_write(vault.database, keys, upgrade_marks=True, delete_every=1)
    monkeypatch.setattr(store, "BUSY_SECONDS", 0.2)
    compact, readers = store.compact, []

    def blocked(settings):
        reader = subprocess.Popen([sys.executable, "-c", HOLD_READ_LOCK, str(settings.database)],
                                  stdout=subprocess.PIPE, text=True)
        readers.append(reader)
        assert reader.stdout.readline() == "held\n"
        compact(settings)

    monkeypatch.setattr(store, "compact", blocked)
    try:
        with pytest.raises(BrainError, match=r"could not compact the index \(database is locked\)"):
            store.index(vault)
    finally:
        for reader in readers:
            reader.kill()
            reader.wait()
    with closing(sqlite3.connect(vault.database)) as connection:
        assert connection.execute("SELECT value FROM meta WHERE key = 'redaction'").fetchone() == (store.COMPACTING,)
    monkeypatch.setattr(store, "compact", compact)
    assert store.index(vault)["added"] == 1 and traces(vault.database, keys) == 0
    with closing(sqlite3.connect(vault.database)) as connection:
        assert connection.execute("SELECT value FROM meta WHERE key = 'redaction'").fetchone() == (store.REDACTION_VERSION,)


def test_index_runs_leave_the_trigger_in_place(vault):
    (vault.corpus / "new.md").write_text("Another kiln note.\n", encoding="utf-8")
    store.index(vault)
    with closing(sqlite3.connect(vault.database)) as connection:
        assert connection.execute("SELECT name FROM sqlite_schema WHERE type = 'trigger'").fetchall() == [
            ("unredacted_write",)]


def test_this_release_keeps_its_own_mark(vault):
    (vault.corpus / "new.md").write_text("A new kiln note.\n", encoding="utf-8")
    counts = store.index(vault)
    assert (counts["added"], counts["unchanged"]) == (1, 1)
    with closing(sqlite3.connect(vault.database)) as connection:
        assert connection.execute("SELECT value FROM meta WHERE key = 'redaction'").fetchone() == (store.REDACTION_VERSION,)


def test_block_lines_each_count_and_blank_means_spaces_or_tabs():
    lines, counts = redact_lines([BEGIN, "AAAA", END, "after", BEGIN, "BBBB", " \t", "free", BEGIN, "CCCC", "\x1c"])
    assert counts == [1, 1, 1, 0, 1, 1, 0, 0, 1, 1, 1]
    assert lines[3] == "after" and lines[7] == "free" and lines[10] == "[redacted]"
    assert redact_text(f"x{KEYS[2]} risk-1026-notes") == ("[redacted] risk-1026-notes", 1)  # no known shape, but a long random word
    words = "task-s" + "k-learn-and-the-other-kiln-packages"
    assert redact_text(words) == (words, 0)
    assert redact_text(f'_{KEYS[0]}_ "a\\n{KEYS[0]}"') == ('_[redacted]_ "a\\n[redacted]"', 2)
    # A block with no end line stops at a code fence, which stays.
    lines, counts = redact_lines(["```", BEGIN, "AAAA", "```", "after", "~~~", BEGIN, "BBBB", "   ~~~", "out"])
    assert lines == ["```", "[redacted]", "[redacted]", "```", "after", "~~~", "[redacted]", "[redacted]", "   ~~~", "out"]
    assert counts == [0, 1, 1, 0, 0, 0, 1, 1, 0, 0]
    # A complete block stays redacted through its end line, past a stray fence line.
    lines, counts = redact_lines(["```", BEGIN, "AAAA", "```", "BBBB", END, "```", "after"])
    assert lines == ["```", *["[redacted]"] * 5, "```", "after"] and counts == [0, 1, 1, 1, 1, 1, 0, 0]
    lines, _ = redact_lines([BEGIN, "AAAA", "~~~", "BBBB", END, "", BEGIN, "CCCC", "~~~", "", "x", END])
    assert lines == [*["[redacted]"] * 5, "", "[redacted]", "[redacted]", "~~~", "", "x", END]
    assert key_shaped(KEYS[1]) and key_shaped(f"tag/{KEYS[0]}") and not key_shaped("build/roof")


def test_pgp_and_encrypted_pem_blocks_keep_their_header_blank_line(tmp_path):
    lines, counts = redact_lines(["intro", PGP_BEGIN, "", "lQVYBGkilnABCDEFGH", "=Ab12", PGP_END, "after"])
    assert lines == ["intro", *["[redacted]"] * 5, "after"] and counts == [0, 1, 1, 1, 1, 1, 0]
    # Armor headers, then the blank line; the next blank line still ends a block with no end line.
    headers = [BEGIN, "Proc-Type: 4,ENCRYPTED", "DEK-Info: AES-128-CBC,00", ""]
    lines, _ = redact_lines([*headers, "MIIEkilnABCD+/EFGH==", "", "after"])
    assert lines == [*["[redacted]"] * 5, "", "after"]
    # The same key indented by a list or a blockquote, and PGP 2's SECRET markers.
    for indent in ("    ", "  ", "> ", "\t", " > "):
        lines, _ = redact_lines([indent + line for line in headers[:3]]
                                + [indent.rstrip(), indent + "MIIEkilnABCD+/EFGH==", indent + "MIIEkilnABCD", "", "after"])
        assert lines == [*["[redacted]"] * 6, "", "after"], indent
    secret_begin, secret_end = PGP_BEGIN.replace("PRIVATE", "SECRET"), PGP_END.replace("PRIVATE", "SECRET")
    lines, _ = redact_lines([secret_begin, "Version: 2.6.3i", "", "lQVYBGkilnABCDEFGH", secret_end, "after"])
    assert lines == [*["[redacted]"] * 5, "after"] and key_shaped(secret_begin)
    # A start line written in prose: the paragraph after its blank line is not key data, so it stays.
    kiln = "The kiln schedule moved to Tuesday. It needs two people."
    lines, _ = redact_lines(["Keys start with", BEGIN, "", kiln, "", "end"])
    assert lines == ["Keys start with", "[redacted]", "", kiln, "", "end"]
    lines, _ = redact_lines([PGP_BEGIN, "Comment: x", "", "kiln", "", "end"])
    assert lines == ["[redacted]", "[redacted]", "", "kiln", "", "end"]
    # After a line that is not a header, a blank line ends the block as before.
    lines, _ = redact_lines([PGP_BEGIN, "lQVY", "", "after", PGP_END])
    assert lines == ["[redacted]", "[redacted]", "", "after", PGP_END]
    assert key_shaped(PGP_BEGIN) and key_shaped(PGP_END.replace("END", "BEGIN"))
    # A final newline ends the last line; it does not add a blank line to the block.
    assert redact_text(PGP_BEGIN + "\n") == ("[redacted]\n", 1)
    # A PGP key as gpg exports it never reaches the index.
    corpus = tmp_path / "notes"
    corpus.mkdir()
    body = [f"lQVYBG{number:04}kilnABCDEFGH+/" for number in range(30)]
    (corpus / "gpg.md").write_text("\n".join(["# Keys", "", "kiln", PGP_BEGIN, "", *body, "=Ab12", PGP_END, "kiln after"])
                                   + "\n", encoding="utf-8")
    # An encrypted PEM key pasted into a list item, indented under it.
    pem = [BEGIN, "Proc-Type: 4,ENCRYPTED", "DEK-Info: AES-128-CBC,00", "", *[f"MIIEpq{n:04}kilnABCDEFGH" for n in range(30)], END]
    (corpus / "listed.md").write_text("\n".join(["# More keys", "", "- kiln key:", *["    " + line for line in pem], "", "kiln"])
                                      + "\n", encoding="utf-8")
    settings = Settings(corpus.resolve(), tmp_path / "index.sqlite3")
    store.index(settings)
    assert b"lqvybg0" not in settings.database.read_bytes().lower()
    assert b"miiepq0" not in settings.database.read_bytes().lower()
    assert not re.search("lQVY|MIIEpq", json.dumps(commands.find(settings, "kiln", limit=50)))


ROOT = Path(__file__).resolve().parents[1]
RUST = ROOT / "rust" / "target" / "debug" / "brain"
# Lines a PGP key block holds after its blank line. Releases up to 73b83f9 stopped hiding the block there.
KEY_LINES = [f"lQVY{number:04}kilnABCDEFGHabcdefgh0123456789" for number in range(28)]


@pytest.fixture(params=["9d09a38", "73b83f9"])
def old_release(request, tmp_path):
    """The source of a real earlier release: one from before redaction, one whose weaker rules wrote mark 1."""
    archive = subprocess.run(["git", "archive", request.param, "src"], cwd=ROOT, capture_output=True)
    if archive.returncode:
        pytest.skip("needs the repository's history")
    folder = tmp_path / "old"
    folder.mkdir()
    subprocess.run(["tar", "x", "-C", folder], input=archive.stdout, check=True)
    return folder / "src"


def brain(command, settings, *args, source=ROOT / "src"):
    return subprocess.run([*command, "--corpus", settings.corpus, "--db", settings.database, *args],
                          env={**os.environ, "PYTHONPATH": str(source)}, capture_output=True, text=True)


@pytest.mark.parametrize("language", ["python", "rust"])
def test_an_index_from_an_old_release_is_never_read_and_always_rebuilt(tmp_path, old_release, language):
    command = [sys.executable, "-m", "brain_cli"] if language == "python" else [RUST]
    if language == "rust" and not RUST.is_file():
        pytest.skip("build the Rust CLI with cargo test first")
    corpus = tmp_path / "notes"
    corpus.mkdir()
    (corpus / "2026-12-01.md").write_text("\n".join(["# Kiln", "", "kiln", *["filler"] * 8, "```", PGP_BEGIN, "Version: x", "",
                                                     *KEY_LINES, PGP_END, "```"]) + "\n", encoding="utf-8")
    settings = Settings(corpus.resolve(), tmp_path / "index.sqlite3")
    assert brain([sys.executable, "-m", "brain_cli"], settings, "index", source=old_release).returncode == 0
    with closing(sqlite3.connect(settings.database)) as connection:
        assert "lQVY0020" in "".join(row[0] for row in connection.execute("SELECT text FROM chunks"))
    everything = " ".join(["kiln", *KEY_LINES])
    reads = [("find", everything), ("ask", everything), ("why", everything), ("recent", "--days", "9999"), ("stats",),
             ("find", "--legacy-fts5", everything)]
    if language == "python":
        reads.append(("embed",))
    for arguments in reads:
        for flags in ((), ("--json",)):
            result = brain(command, settings, *flags, *arguments)
            assert (result.returncode, result.stdout) == (1, ""), arguments
            assert result.stderr == f"brain: {store.OUTDATED}\n" and "run brain index" in store.OUTDATED
    assert '"added": 1' in brain(command, settings, "--json", "index").stdout  # an ordinary run, not --rebuild
    result = brain(command, settings, "find", "-n", "50", everything)
    assert result.returncode == 0 and "[redacted]" in result.stdout and "lQVY" not in result.stdout
    assert b"lqvy00" not in settings.database.read_bytes().lower()


def test_mcp_tools_refuse_an_old_index_until_sync(vault):
    from types import SimpleNamespace

    from brain_cli import mcp_server

    with closing(sqlite3.connect(vault.database, isolation_level=None)) as connection:
        connection.execute("UPDATE meta SET value = '1' WHERE key = 'redaction'")
    server = mcp_server.Brain(vault)
    server.ready.set()

    def call(name, **arguments):
        return mcp_server.answer(server, name, arguments, lambda _: SimpleNamespace(iter_errors=lambda _: iter(())))

    calls = [("search", {"query": "kiln"}), ("ask", {"query": "kiln"}), ("why", {"query": "kiln"}), ("recent", {}),
             ("read_note", {"file": "vault.md"}), ("stats", {})]
    if "recall" in server.specs:
        calls.append(("recall", {"request": "kiln", "open": ["vault.md:1"]}))
    for name, arguments in calls:
        assert call(name, **arguments) == (f"brain: {store.OUTDATED}", None, True), name
    assert not call("sync")[2]
    assert not any(call(name, **arguments)[2] for name, arguments in calls[:6])


def test_a_compaction_never_vouches_for_text_an_older_release_wrote_meanwhile(vault):
    """Releases with mark 1 also wrote "pending" while they compacted. That word must not become this release's mark."""
    with closing(sqlite3.connect(vault.database, isolation_level=None)) as connection:
        connection.execute("UPDATE meta SET value = 'pending' WHERE key = 'redaction'")
    store.compact(vault)
    with pytest.raises(BrainError, match="run brain index"):
        commands.stats(vault)
    assert store.index(vault)["added"] == 1


def test_a_change_of_the_rules_needs_a_new_redaction_version():
    """An index keeps what the rules of its time let through. When this fails, raise REDACTION_VERSION in store.py and
    store.rs, bring redact.rs in line, and write the new pair here."""
    digest = hashlib.sha256(b"".join(Path(redact.__file__).with_name(name).read_bytes() for name in ("redact.py", "redact_rules.txt"))).hexdigest()[:16]
    assert (store.REDACTION_VERSION, digest) == ("6", "4b9953dfbec6e18d")
    rust = (ROOT / "rust" / "src" / "store.rs").read_text(encoding="utf-8")
    assert f'REDACTION_VERSION: &str = "{store.REDACTION_VERSION}"' in rust
    assert f'COMPACTING: &str = "{store.COMPACTING}"' in rust and store.OUTDATED in rust


# What stands between the angle marks must be hidden.
NAMED = [
    "password: <hunter2x>", "The password is <Tr0ub4dor&3>.", "the wifi password for the kiln shed is <Kiln2026x>, ok",
    "DB_PASSWORD=<ab12cd34>", "**Password:** <Zk9!aa>", "| password | <hunter2x> |", '{"password":"<abc123x>","user":1}',
    "we changed the password to <New2Pass>", "the router password was\n<hunter2x>", "> the password is\n> <hunter2x>",
    "password `<Kiln2026x>` works", "My passphrase is still <$ecretKiln>", "password: <482133>", "pw: <zxc123v>",
    "postgres://bob:<s3>@db/kiln", "api_key = <0123456789abcdef0123>", "client secret is <7f3a9b2c1d4e5f60718293a4>",
    "Authorization: Bearer <abcdef0123456789abcdef>", "the secret key: <Zx9Yw8Vu7Ts6Rq5Po4Nm3>",
]
PROSE = [
    "The password is stored in the vault.", "password: see note 12", "password is required!", "password is **required**",
    "The password is 16-character minimum", "The password policy was changed on 2026-12-05", "password: 2026-12-05",
    "the password is v2.3.1", "password: https://vault.example.com/item/123", "The password manager is 1Password8",
    "the password for the shed is due 2026-12-01", "password: docs/2026-setup.md", "password: ${DB_PASS1}",
    "password = db.Column(db.String(120))", "password: <your password1>", "the token is 2026-12-05", "tokens: 12345 used",
    "compass: 12345x", "pass: 12/15 tests", "secret: kiln-2026-rotation-plan-notes", "the API key was rotated in 2026",
    "the password is alice@example.com", "a password reset2026 note", "the secret to 2026growth is patience",
    "I use sk-\nlearn-for-everything-in-the-lab-now", "we use sk-learn\ninternationalization-of-the-lab and more",
    "sk-\n--------------------", "risk-1026-notes\nabcdefgh12345678",
]


@pytest.mark.parametrize("line", NAMED)
def test_a_secret_that_follows_its_name_is_hidden(line):
    secret = re.search("<(.*)>", line)[1]
    clean, count = redact_text("Kiln.\n" + line.replace(f"<{secret}>", secret) + "\nafter")
    assert clean == "Kiln.\n" + line.replace(f"<{secret}>", "[redacted]") + "\nafter" and count == 1
    assert redact_text(clean) == (clean, 0)


@pytest.mark.parametrize("text", PROSE)
def test_prose_about_passwords_and_tokens_stays(text):
    assert redact_text(text) == (text, 0)


@pytest.mark.parametrize("join", ["\n", "  \n", "\\\n    ", "\n> "])
def test_a_token_broken_over_lines_is_hidden(join):
    lead = "> " if ">" in join else ""
    for key in KEYS[:3]:
        for cut in (3, len(key) // 2, len(key) - 3):  # within the prefix, in the middle, near the end
            broken = f"{lead}the kiln {key[:cut]}{join}{key[cut:]} after"
            clean, count = redact_text(broken)
            if clean.count("[redacted]") == 1:  # the first line held a whole token, and three characters are left
                assert cut == len(key) - 3 and count == 1 and key[:cut] not in clean
            else:
                assert count == 2 and clean.endswith("[redacted] after") and key[:cut] not in clean and key[cut:] not in clean
    long = "sk-" + "aB3xY9" * 25
    lines, counts = redact_lines([lead + part for part in (long[:60], long[60:120], long[120:])] + ["JavaScript next"])
    assert lines == [lead + "[redacted]"] * 3 + ["JavaScript next"] and counts == [1, 1, 1, 0]
    assert redact_text(f"{KEYS[0]}\nJavaScript is next")[0] == "[redacted]\nJavaScript is next"
    assert redact_text(f"{KEYS[0][:9]}\n{BEGIN}\nAAAA\n{END}")[0].endswith("\n[redacted]\n[redacted]\n[redacted]")


DATA = [f"MIIE{number:04}kilnABCDEFGHabcdefgh01234567" for number in range(6)]


@pytest.mark.parametrize("lines", [
    "\n\n".join([BEGIN, *DATA, "c2hvcnQ=", END]).split("\n"),  # each line a paragraph, as some editors paste
    [BEGIN, *DATA[:3], "", "  ", *DATA[3:], END],
    [BEGIN, *DATA[:3], "", *DATA[3:]],  # and no end line
    "\n\n".join("- " + line for line in [BEGIN, *DATA, END]).split("\n"),
    [f"{number}. {line}" for number, line in enumerate([BEGIN, *DATA[:2], END], 1)],
    [BEGIN.replace(" PRIVATE", "\nPRIVATE").split("\n")[0], BEGIN.split("RSA ")[1], *DATA, END],  # a wrapped start line
    [BEGIN.replace("--", "\u2014"), *DATA, END.replace("--", "\u2014")],  # joined dashes
    [BEGIN.replace("-----", "---- ", 1).replace("-----", " ----"), "Comment: kiln", *DATA, END],
], ids=["paragraphs", "blank lines", "no end", "list", "numbers", "wrapped", "dashes", "SSH2"])
def test_a_key_block_is_hidden_however_it_was_pasted(lines):
    clean, counts = redact_lines(["before", *lines, "", "The kiln needs two people.", "", "internationalization", "after"])
    text = "\n".join(clean)
    assert "MIIE" not in text and "c2hv" not in text and "KEY" not in text
    assert text.startswith("before\n[redacted]") and text.endswith("\n\nThe kiln needs two people.\n\ninternationalization\nafter")
    assert len(clean) == len(counts) == len(lines) + 6


@pytest.fixture
def named(tmp_path):
    """Two notes whose names differ only in the key they hold, one in a folder named after a key."""
    corpus = tmp_path / "notes"
    (corpus / KEYS[1]).mkdir(parents=True)
    keys = [KEYS[0], KEYS[0][:-1] + "x"]
    (corpus / f"{keys[0]}.md").write_text("# One\n\n2026-12-01 kiln one\n", encoding="utf-8")
    (corpus / f"{keys[1]}.md").write_text(f"# Two {KEYS[2]}\n\n2026-12-02 kiln two\n", encoding="utf-8")
    (corpus / KEYS[1] / "kiln.md").write_text("2026-12-03 kiln three\n", encoding="utf-8")
    settings = Settings(corpus.resolve(), tmp_path / "index.sqlite3")
    store.index(settings)
    return settings, [*keys, *KEYS]


def test_keys_in_file_names_are_masked_everywhere_and_their_cites_still_open(named):
    settings, keys = named
    payloads = [commands.find(settings, "kiln"), commands.ask(settings, "kiln"), commands.why(settings, "kiln"),
                commands.recent(settings, "kiln", 100_000)]
    for payload in payloads:
        assert len(payload["hits"]) == 3 and not any(key in json.dumps(payload) for key in keys)
        assert len({hit["cite"] for hit in payload["hits"]}) == 3
    for hit in payloads[0]["hits"]:
        assert re.fullmatch(r"\[redacted-[0-9a-f]{6}\](/kiln)?\.md", hit["file"])
        note = notefiles.read_note(settings, hit["cite"])
        assert note["text"].split("\n")[0] == hit["text"] and (note["file"], note["cite"]) == (hit["file"], hit["cite"])
        with store.database(settings) as db:
            text = recall.Session().answer(db, "", open=[hit["cite"]])
        assert hit["text"] in text and f"[{hit['cite']} " in text and not any(key in text for key in keys)
    # The real path opens the note too, and comes back masked.
    assert notefiles.read_note(settings, f"{keys[0]}.md")["file"] == redact_path(f"{keys[0]}.md")
    assert redact_path("projects/kiln-2026.md") == "projects/kiln-2026.md"


def test_errors_and_warnings_hold_no_key(named, capsys):
    settings, keys = named
    flags = ["--corpus", str(settings.corpus), "--db", str(settings.database)]
    os.link(settings.corpus / f"{keys[0]}.md", settings.corpus.parent / "link")
    calls = [["index"], ["find", "kiln"], ["--json", "find", keys[0]], ["config"], ["--json", "config"], ["stats"],
             ["index", "--config", f"{keys[0]}.toml"], ["init", str(settings.corpus / f"{keys[1]}.md")]]
    for call in calls:
        cli.main([*flags, *call])
        output = "".join(capsys.readouterr())
        assert output and not any(key in output for key in keys), call
    cli.main(["--corpus", str(settings.corpus / KEYS[1]), "config"])
    assert KEYS[1] not in "".join(capsys.readouterr())
    for file in (f"{keys[0]}.md:999", f"no-{keys[0]}.md"):
        with pytest.raises(BrainError) as refused:
            notefiles.read_note(settings, file)
        assert "[redacted" in redact_text(str(refused.value))[0]


def test_no_text_makes_the_rules_scan_in_circles():
    """Each of these took minutes when a rule read the rest of the line again from every place it could start."""
    for text in ("token=" * 40_000, "-" * 200_000, "xsk-" * 40_000, "password: " + "a." * 80_000, "://a:" * 40_000,
                 (BEGIN + "\n\n") * 20_000):
        start = time.perf_counter()
        redact_text(text)
        assert time.perf_counter() - start < 20  # a second or two on a quiet machine
    long = "a1B2" * 100
    assert redact_text(f"token: {long}, then") == ("token: [redacted], then", 1)
