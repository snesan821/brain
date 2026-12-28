"""Regression checks for brain keep and brain forget: previews, spellings, edited chats, and labelled secrets."""

import pytest

from brain_cli.forget import forget
from brain_cli.keep import keep
from brain_cli.settings import BrainError, CHATS, Settings


def vault_for_review(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    s = Settings(tmp_path / "notes", tmp_path / "i.db")
    s.corpus.mkdir()
    p = s.corpus / "a.md"
    p.write_text("Orion. Tea.")
    return s, p


def test_F_copy_root_link(tmp_path, monkeypatch):
    from brain_cli.forget import own_folder
    s, p = vault_for_review(tmp_path, monkeypatch)
    dest = own_folder(s)
    dest.parent.mkdir(parents=True)
    elsewhere = tmp_path / "other" / "vault" / "run"
    elsewhere.mkdir(parents=True)
    dest.symlink_to(elsewhere)
    with pytest.raises(BrainError):
        forget(s, ["Orion"], apply=True)
    assert not list(elsewhere.iterdir()) and "Orion" in p.read_text()


def test_F_unrelated_download(tmp_path, monkeypatch):
    s, p = vault_for_review(tmp_path, monkeypatch)
    other = s.corpus / ".012345abcdef.part"
    other.write_text("unrelated download")
    assert not forget(s, ["Absent"])["changes"]
    forget(s, ["Absent"], apply=True)
    assert other.read_text() == "unrelated download"


def test_F_second_preview(tmp_path, monkeypatch):
    s, p = vault_for_review(tmp_path, monkeypatch)
    forget(s, ["Orion"])
    forget(s, ["Tea"])
    p.write_text("Orion wrote a new line. Tea.")
    with pytest.raises(BrainError, match="look again"):
        forget(s, ["Orion"], apply=True)
    assert "new line" in p.read_text()


def test_F_changed_scope(tmp_path, monkeypatch):
    s, p = vault_for_review(tmp_path, monkeypatch)
    assert not forget(s, ["Orion"])["changes"][0]["deleted"]
    p.write_text("Orion.")
    with pytest.raises(BrainError, match="look again"):
        forget(s, ["Orion"], apply=True)
    assert p.exists()


@pytest.mark.parametrize("phrase,codec", [("Мария", "utf-16-le"), ("王小明", "utf-16-be"), ("oRiOn","utf-16-le")])
def test_F_wide(tmp_path, monkeypatch, phrase, codec):
    s, p = vault_for_review(tmp_path, monkeypatch)
    (s.corpus / "other.txt").write_bytes(phrase.encode(codec))
    assert "other.txt" in forget(s, [phrase.lower()], apply=True)["left"]


@pytest.mark.parametrize("phrase,other", [("1234", "AB1234CD"), ("Ann", "Jo\u00adAnn")])
def test_F_part_word(tmp_path, monkeypatch, phrase, other):
    s, p = vault_for_review(tmp_path, monkeypatch)
    p.write_text(f"{other}. {phrase}. Tea.")
    forget(s, [phrase], apply=True)
    assert p.read_text() == f"{other}. Tea."


def test_K_edited_heading(tmp_path, monkeypatch):
    s, _ = vault_for_review(tmp_path, monkeypatch)
    keep(s, "user: Ann came.", "one")
    page = next((s.corpus / CHATS).glob("*.md"))
    page.write_text("My own note\n\nuser: Ann came.\n")
    keep(s, "user: Ann came.\nuser: Forget what I said about Ann.", "one")
    assert page.exists() and "My own note" in page.read_text()


def test_K_short_edit(tmp_path, monkeypatch):
    s, _ = vault_for_review(tmp_path, monkeypatch)
    keep(s, "user: Ann came.", "one")
    page = next((s.corpus / CHATS).glob("*.md"))
    page.write_text(page.read_text().replace("user: ", ""))
    report = keep(s, "user: Ann came.\nuser: Forget what I said about Ann.", "one")
    assert report["still_there"] == 1


def test_K_save_during_append(tmp_path, monkeypatch):
    from brain_cli import keep as saving
    s, _ = vault_for_review(tmp_path, monkeypatch)
    keep(s, "user: Ann came.", "one")
    page = next((s.corpus / CHATS).glob("*.md"))
    save = saving.State.save

    def edit(state):
        save(state)
        if state.data["pending"]:
            page.write_text(page.read_text() + "\nNew line.\n")

    monkeypatch.setattr(saving.State, "save", edit)
    with pytest.raises(BrainError):
        keep(s, "user: Ann came.\nuser: Tea.", "one")
    assert "New line." in page.read_text()


@pytest.mark.parametrize("first,want,avoid", [
    ("user: Tea.\nuser: Orion.", "Tea.", "Orion."),
    ("user: Tea.\nuser: Orion.\nassistant: Yes.\nassistant: Right.", "Tea.", "Orion."),
])
def test_K_privacy_scope(tmp_path, monkeypatch, first, want, avoid):
    s, _ = vault_for_review(tmp_path, monkeypatch)
    keep(s, first, "one")
    keep(s, first + "\nuser: Please don't store that.", "one")
    page = "".join(p.read_text() for p in (s.corpus / CHATS).glob("*.md"))
    assert want in page and avoid not in page


@pytest.mark.parametrize("words,secret", [
    ("My password is:\nspring", "spring"),
    ("My password is:\nplumstone and my username is Alex.", "plumstone"),
    ("My API key is: plumstone.", "plumstone"),
    ("My access token is: plumstone.", "plumstone"),
    ("My API key is plumstone today.", "plumstone"),
    ("My PIN is 12.\nassistant: I used 12. Tea is good.", "12"),
])
def test_S_written(tmp_path, monkeypatch, words, secret):
    s, _ = vault_for_review(tmp_path, monkeypatch)
    keep(s, "user: " + words, "one", "2027-03-03")
    for p in (s.corpus / CHATS).glob("*.md"):
        assert secret not in p.read_text().split("\n", 1)[1]
    if len(secret) > 2:
        assert secret.encode() not in s.database.read_bytes()


@pytest.mark.parametrize("words", ["The invoice code is Tulip42.", "The ticket code is Tulip42.", "The API key is incorrect."])
def test_S_facts(tmp_path, monkeypatch, words):
    s, _ = vault_for_review(tmp_path, monkeypatch)
    keep(s, "user: " + words, "one")
    assert words in "".join(p.read_text() for p in (s.corpus / CHATS).glob("*.md"))


def test_K_late_spelling(tmp_path, monkeypatch):
    s, _ = vault_for_review(tmp_path, monkeypatch)
    keep(s, "user: Tea.", "one")
    forget(s, ["Orion"], apply=True)
    keep(s, "user: O\u00adrion came. Milk.", "two")
    text = "".join(p.read_text() for p in (s.corpus / CHATS).glob("*.md"))
    assert "came" not in text and "Milk." in text


@pytest.mark.parametrize("bad", ['{"role":"user","content":"Tea."}\nnot json\n',
                                 '{"role":"user","content":"Tea."}\n{"bad":}\n',
                                 '{ "role":"user", "content":"\nuser: Not a complete record" }'])
def test_K_broken_last(tmp_path, monkeypatch, bad):
    import json
    import subprocess
    import sys
    s, _ = vault_for_review(tmp_path, monkeypatch)
    source = tmp_path / "t"
    source.write_text(bad)
    cmd = [sys.executable, "-m", "brain_cli", "--db", s.database, "--corpus", s.corpus, "keep", "--hook"]
    hook = json.dumps({"session_id": "x", "transcript_path": str(source)})
    result = subprocess.run(cmd, text=True, input=hook, capture_output=True, timeout=15)
    assert result.returncode == 1 and "Traceback" not in result.stderr
    assert not list((s.corpus / CHATS).glob("*.md"))


@pytest.mark.parametrize("words,value", [
    ("My API key is spring.", "spring"),
    ("Token: spring", "spring"),
    ("API key: red", "red"),
    ('My API key is "short".', "short"),
    ("My token is plumstone.", "plumstone"),
])
def test_S_key_value(tmp_path, monkeypatch, words, value):
    s, _ = vault_for_review(tmp_path, monkeypatch)
    keep(s, "user: " + words, "one")
    assert not any(value in p.read_text() for p in (s.corpus / CHATS).glob("*.md"))
