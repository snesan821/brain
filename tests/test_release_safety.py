"""Regression tests for the chat and deletion commands."""
import json
import os
import subprocess
import sys
import threading

import pytest

from brain_cli import forget, keep, notefiles
from brain_cli.settings import BrainError, CHATS, Settings


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "notes"
    root.mkdir()
    return Settings(root, tmp_path / "i.db")


def contents(vault):
    return "".join(p.read_text() for p in (vault.corpus / CHATS).glob("*.md"))


def run_cli(vault, *args, stdin=""):
    from pathlib import Path
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    return subprocess.run([sys.executable, "-m", "brain_cli", "--corpus", str(vault.corpus), "--db", str(vault.database),
                           *args], env=env, input=stdin, text=True, capture_output=True, timeout=20)


def test_F13_literal(vault):
    p = vault.corpus / "a.md"
    p.write_text("A.*Bee. A Bee. A/Bee. Keep.")
    forget.forget(vault, ["A.*Bee"], apply=True)
    assert p.read_text() == "A Bee. A/Bee. Keep."


def test_F14_sentence(vault):
    p = vault.corpus / "a.md"
    p.write_text("Keep this. Red. Lion. Keep that.")
    forget.forget(vault, ["Red Lion"], apply=True)
    assert p.read_text() == "Keep this. Red. Lion. Keep that."


def test_F25_number_sentence(vault):
    p = vault.corpus / "a.md"
    p.write_text("Keep this. 123. 456. Keep that.")
    forget.forget(vault, ["123456"], apply=True)
    assert p.read_text() == "Keep this. 123. 456. Keep that."


def test_F21_chat_heading(vault):
    keep.keep(vault, "user: I own a cat.", "one")
    forget.forget(vault, ["chat"], apply=True)
    assert "own a cat" in contents(vault)


def test_F15_readonly(vault):
    first, last = (vault.corpus / name for name in ("a.md", "z.md"))
    for p in first, last:
        p.write_text("Beatrix. Keep.")
    last.chmod(0o400)
    with pytest.raises((OSError, BrainError)):
        forget.forget(vault, ["Beatrix"], apply=True)
    assert "Beatrix" in first.read_text() and "Beatrix" in last.read_text()


def test_F16_two_forgets(vault, monkeypatch):
    p = vault.corpus / "a.md"
    p.write_text("Beatrix. Marlow. Keep.")
    first_ready, proceed = threading.Event(), threading.Event()
    original = forget.plan
    def pause(*args, **kwargs):
        result = original(*args, **kwargs)
        if args[1] == ["Marlow"]:
            first_ready.set()
            proceed.wait(3)
        return result
    monkeypatch.setattr(forget, "plan", pause)
    errors = []
    def other():
        try:
            forget.forget(vault, ["Marlow"], apply=True)
        except BrainError as exc:
            errors.append(exc)
    thread = threading.Thread(target=other)
    thread.start()
    try:
        assert first_ready.wait(5)
        forget.forget(vault, ["Beatrix"], apply=True)
    finally:
        proceed.set()
        thread.join()
    assert "Beatrix" not in p.read_text() and "Keep" in p.read_text()
    assert errors or "Marlow" not in p.read_text()


def test_F23_unreadable_dir(vault):
    p = vault.corpus / "sealed"
    p.mkdir()
    (p / "a.md").write_text("Beatrix")
    p.chmod(0)
    try:
        result = run_cli(vault, "forget", "Beatrix", "--yes")
        assert result.returncode and "nothing left" not in result.stdout
    finally:
        p.chmod(0o700)


def test_F28_keep_edit(vault, monkeypatch):
    keep.keep(vault, "user: Beatrix bought a pen.\nuser: Other.", "a")
    original = forget.plan
    def pause(*args, **kwargs):
        edits = original(*args, **kwargs)
        keep.keep(vault, "user: Beatrix bought a pen.\nuser: Other.\nuser: Untouched.", "a")
        return edits
    monkeypatch.setattr(forget, "plan", pause)
    try:
        forget.forget(vault, ["Beatrix"], apply=True)
    except BrainError:
        pass
    assert "Untouched" in contents(vault)


def test_F29_readonly_folder(vault):
    first = vault.corpus / "a.md"
    first.write_text("Beatrix. Keep.")
    folder = vault.corpus / "z"
    folder.mkdir()
    (folder / "b.md").write_text("Beatrix. Keep.")
    folder.chmod(0o500)
    try:
        with pytest.raises((OSError, BrainError)):
            forget.forget(vault, ["Beatrix"], apply=True)
        assert "Beatrix" in first.read_text()
    finally:
        folder.chmod(0o700)


def test_F17_mixed_case(vault):
    (vault.corpus / "a.txt").write_text("мАрИя")
    assert "a.txt" in forget.forget(vault, ["Мария"], apply=True)["left"]


def test_F20_late_number(vault):
    keep.keep(vault, "user: Dial 081577.\nuser: Hi", "one")
    forget.forget(vault, ["081577"], apply=True)
    keep.keep(vault, "user: Call 0815-77.", "two")
    assert "0815-77" not in contents(vault)


def test_K13_hook_destination(vault, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "other").mkdir()
    p = tmp_path / "transcript"
    p.write_text("user: Nightingale")
    (project / "brain.toml").write_text('[brain]\ndatabase="other.db"\ncorpus="other"\n')
    setup = run_cli(vault, "--json", "keep", "--setup")
    cmd = json.loads(setup.stdout)["hook"]["hooks"]["SessionEnd"][0]["hooks"][0]["command"]
    import shlex
    from pathlib import Path
    words = shlex.split(cmd)
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    result = subprocess.run([sys.executable, "-m", "brain_cli", *words[words.index("keep"):]], cwd=project, env=env, input=json.dumps({"session_id":"a","transcript_path":str(p)}),
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0 and "Nightingale" in contents(vault)
    assert not (project / "other.db").exists() and b"Nightingale" in vault.database.read_bytes()


def test_K15_readonly_setup(vault):
    config = vault.corpus.parent / "readonly.toml"
    config.write_text("[brain]\nread_only=true\n")
    result = run_cli(vault, "--config", str(config), "keep", "--setup")
    assert result.returncode == 1 and not (vault.corpus / CHATS).exists()


def hook(vault, path, session="one"):
    return run_cli(vault, "keep", "--hook", stdin=json.dumps({"session_id": session, "transcript_path": str(path)}))


def test_K09_broken_json(vault, tmp_path):
    p = tmp_path / "transcript"
    p.write_text('{"role":')
    result = hook(vault, p)
    assert result.returncode == 1 and "Traceback" not in result.stderr and not contents(vault)


def test_K10_bad_session(vault, tmp_path):
    p = tmp_path / "transcript"
    p.write_text("user: Hey")
    result = hook(vault, p, ["bad"])
    assert result.returncode == 1 and "Traceback" not in result.stderr and not contents(vault)


def test_K16_malformed_middle(vault, tmp_path):
    p = tmp_path / "transcript"
    p.write_text('{"role":"user","content":"First"}\n{"ro\n{"role":"user","content":"Last"}')
    result = hook(vault, p)
    assert result.returncode == 1 and not contents(vault)


def test_K11_repeat_turn(vault):
    keep.keep(vault, "user: Same", "id")
    keep.keep(vault, "user: Same\nuser: Same", "id")
    assert contents(vault).count("Same") == 2


def test_K18_crash_replay(vault, monkeypatch):
    write = keep.write_whole
    def crash(path, data, *args):
        write(path, data, *args)
        if path.suffix == ".md":
            raise InterruptedError()
    with monkeypatch.context() as m:
        m.setattr(keep, "write_whole", crash)
        with pytest.raises(InterruptedError):
            keep.keep(vault, "user: Same", "id")
    keep.keep(vault, "user: Same", "id")
    assert contents(vault).count("Same") == 1


def test_K12_late_wish(vault):
    first = "user: Marlow has two dogs.\nassistant: Got it."
    keep.keep(vault, first, "id")
    result = run_cli(vault, "keep", "-", "--session", "id", stdin=first + "\nuser: Forget what I said about Marlow.")
    assert "Marlow" not in contents(vault) or result.returncode == 1 and "brain forget" in result.stderr


def test_K19_reused_id(vault):
    keep.keep(vault, "user: First", "id")
    with pytest.raises(BrainError):
        keep.keep(vault, "user: Different", "id")
    assert "First" in contents(vault)


def test_K14_truncated_wish(vault):
    keep.keep(vault, "user: Nightingale " + "x" * 7990 + " Don't store this.", "id")
    assert "Nightingale" not in contents(vault)


@pytest.mark.parametrize("secret,value", [
    ("My PIN:1234.", "1234"),
    ("My PIN is 12.", "12"),
    ("My password is:\nvioletmeadow", "violetmeadow"),
    ("My API key is violetmeadow.", "violetmeadow"),
    ("My access token is violetmeadow.", "violetmeadow"),
])
def test_S01_plain(vault, secret, value):
    keep.keep(vault, "user: " + secret, "id", "2027-03-03")
    assert value not in contents(vault).partition("user:")[2]


def test_S02_title(vault):
    keep.keep(vault, "user: Hi")
    try:
        notefiles.remember(vault, "The shed is red.", title="Garden. My PIN is 8071.")
    except BrainError:
        pass
    assert all("8071" not in p.read_text() for p in vault.corpus.rglob("*.md"))


def test_S03_order(vault):
    keep.keep(vault, "user: My order number is Tulip42.")
    assert "Tulip42" in contents(vault)


def test_D01_totals():
    from pathlib import Path
    doc = (Path(__file__).resolve().parents[1] / "KEEP.md").read_text()
    assert "10 of 36 forms were right with it and 11 without" in doc


def test_F27_preview_scope(vault):
    p = vault.corpus / "a.md"
    p.write_text("# Beatrix\n" + "garden " * 75 + "\nLast item.")
    preview = run_cli(vault, "forget", "Beatrix")
    assert "a.md" in preview.stdout and "Last item." in preview.stdout
    assert p.exists()


def test_K21_no_leak_from_state_link(vault, tmp_path):
    folder = vault.corpus / CHATS
    folder.mkdir()
    source = tmp_path / "elsewhere.json"
    source.write_text('{"private":"Canary"}')
    state = folder / keep.STATE
    state.symlink_to(source)
    with pytest.raises(BrainError):
        keep.keep(vault, "user: Hi")
    assert state.is_symlink() and source.read_text() == '{"private":"Canary"}'


def test_K22_note_link(vault, tmp_path):
    keep.keep(vault, "user: Hello", "one")
    p = next((vault.corpus / CHATS).glob("*.md"))
    outside = tmp_path / "elsewhere"
    outside.write_text("Canary")
    p.rename(p.with_suffix(".bak"))
    p.hardlink_to(outside)
    with pytest.raises(BrainError):
        keep.keep(vault, "user: Hello\nassistant: Hi", "one")
    assert outside.read_text() == "Canary"
