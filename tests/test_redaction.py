"""Keys are redacted before indexing, so hits and the index file never hold them; hard-linked notes are skipped."""

import json
import os
import sqlite3

import pytest

from brain_cli import commands, store
from brain_cli.redact import key_shaped, redact_lines, redact_text
from brain_cli.settings import Settings

# Fake keys are assembled at run time so the source holds no key-shaped text.
KEYS = ("gh" + "p_" + "Q7" * 18, "AK" + "IA" + "Q" * 16, "sk-" + "proj-" + "a1B2" * 6, "xo" + "xb-" + "1234567890ab")
BEGIN = "-----" + "BEGIN" + " RSA PRIVATE KEY-----"
END = "-----" + "END" + " RSA PRIVATE KEY-----"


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


def test_older_indexes_are_redacted_on_output_and_rebuilt_by_index(vault):
    with sqlite3.connect(vault.database) as connection:
        connection.execute("DELETE FROM meta WHERE key = 'redaction'")
        connection.execute("UPDATE chunks SET text = text || ' ' || ?", (KEYS[0],))
    assert KEYS[0] not in json.dumps(commands.find(vault, "kiln", limit=50))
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


def test_block_lines_each_count_and_blank_means_spaces_or_tabs():
    lines, counts = redact_lines([BEGIN, "AAAA", END, "after", BEGIN, "BBBB", " \t", "free", BEGIN, "CCCC", "\x1c"])
    assert counts == [1, 1, 1, 0, 1, 1, 0, 0, 1, 1, 1]
    assert lines[3] == "after" and lines[7] == "free" and lines[10] == "[redacted]"
    assert redact_text(f"x{KEYS[0]} risk-1026-notes") == (f"x{KEYS[0]} risk-1026-notes", 0)
    assert key_shaped(KEYS[1]) and key_shaped(f"tag/{KEYS[0]}") and not key_shaped("build/roof")
