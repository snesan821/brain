"""brain setup prints or runs each agent's own registration command and never writes agent configs."""

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from brain_cli import agents

ROOT = Path(__file__).resolve().parents[1]
FAKE = """#!/bin/sh
printf '%s' "$(basename "$0")" >> "$FAKE_LOG"
for argument in "$@"; do printf ' [%s]' "$argument" >> "$FAKE_LOG"; done
printf '\n' >> "$FAKE_LOG"
echo "registered by fake $(basename "$0")"
"""


@pytest.fixture
def world(tmp_path):
    home = tmp_path / "home"
    configs = {".claude.json": '{"mcpServers": {}}\n', ".codex/config.toml": "model = 'x'\n",
               ".gemini/settings.json": "{}\n", ".cursor/mcp.json": '{"mcpServers": {}}\n'}
    for name, text in configs.items():
        (home / name).parent.mkdir(parents=True, exist_ok=True)
        (home / name).write_text(text, encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("claude", "codex", "gemini", "cursor-agent"):
        (bin_dir / name).write_text(FAKE, encoding="utf-8")
        (bin_dir / name).chmod(stat.S_IRWXU)
    notes = tmp_path / "notes"
    notes.mkdir()
    return {"tmp": tmp_path, "home": home, "bin": bin_dir, "notes": notes, "log": tmp_path / "calls.log"}


def snapshot(folder):
    return {str(path.relative_to(folder)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(folder.rglob("*")) if path.is_file()}


def run(world, *args, path=None):
    env = {"PATH": os.pathsep.join([str(path or world["bin"]), "/usr/bin", "/bin"]), "HOME": str(world["home"]),
           "PYTHONPATH": str(ROOT / "src"), "FAKE_LOG": str(world["log"]),
           "XDG_CONFIG_HOME": str(world["home"] / ".config"), "XDG_DATA_HOME": str(world["home"] / ".local/share")}
    process = subprocess.run([sys.executable, "-m", "brain_cli", "--corpus", str(world["notes"]), *args],
                             cwd=world["tmp"], env=env, capture_output=True, text=True, encoding="utf-8")
    assert process.returncode == 0, process.stderr
    return process


def uvx(world):
    return ["uvx", "--from", agents.PACKAGE, "brain", "mcp", "--corpus", str(world["notes"].resolve())]


def test_prints_commands_without_running_anything(world):
    before = snapshot(world["home"])
    payload = json.loads(run(world, "--json", "setup").stdout)
    server = uvx(world)
    assert payload["server"] == server
    commands = {entry["agent"]: entry["command"] for entry in payload["agents"]}
    assert commands == {
        "claude": ["claude", "mcp", "add", "-s", "user", "brain", "--", *server],
        "codex": ["codex", "mcp", "add", "brain", "--", *server],
        "gemini": ["gemini", "mcp", "add", "-s", "user", "brain", "uvx", "--", *server[1:]],
        "cursor": None,
    }
    cursor = payload["agents"][3]
    assert cursor["mcp_json"] == {"mcpServers": {"brain": {"command": "uvx", "args": server[1:]}}}
    assert all(entry["found"] and not entry["applied"] for entry in payload["agents"])
    assert not world["log"].exists() and snapshot(world["home"]) == before
    text = run(world, "setup", "codex").stdout
    assert text.startswith("codex: codex mcp add brain -- uvx --from ") and not world["log"].exists()


def test_apply_runs_only_the_agents_own_cli_and_writes_no_config(world):
    before = snapshot(world["home"])
    payload = json.loads(run(world, "--json", "setup", "all", "--apply").stdout)
    assert snapshot(world["home"]) == before
    calls = world["log"].read_text(encoding="utf-8").splitlines()
    server = " ".join(f"[{part}]" for part in uvx(world))
    assert calls == [
        f"claude [mcp] [add] [-s] [user] [brain] [--] {server}",
        f"codex [mcp] [add] [brain] [--] {server}",
        f"gemini [mcp] [add] [-s] [user] [brain] [uvx] [--] " + server.removeprefix("[uvx] "),
    ]
    applied = {entry["agent"]: (entry["applied"], entry["exit_code"], entry["output"]) for entry in payload["agents"]}
    assert applied["claude"] == (True, 0, "registered by fake claude")
    assert applied["cursor"] == (False, None, None)
    text = run(world, "setup", "gemini", "--apply").stdout
    assert text.startswith("gemini: ran gemini mcp add -s user brain uvx -- --from ") and "(exit 0)" in text


def test_missing_agents_are_reported_not_run(world, tmp_path):
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    payload = json.loads(run(world, "--json", "setup", "all", "--apply", path=empty).stdout)
    assert [entry["found"] for entry in payload["agents"]] == [False] * 4
    assert not any(entry["applied"] for entry in payload["agents"]) and not world["log"].exists()
    assert "claude: not found on PATH" in run(world, "setup", path=empty).stdout


@pytest.mark.parametrize("found, expected", [
    ("/opt/tools/bin/brain", ["/opt/tools/bin/brain", "mcp"]),
    ("/opt/u/.cache/uv/archive-v0/abc/bin/brain", ["uvx", "--from", agents.PACKAGE, "brain", "mcp"]),
    ("/tmp/build/bin/brain", ["uvx", "--from", agents.PACKAGE, "brain", "mcp"]),
    (None, ["uvx", "--from", agents.PACKAGE, "brain", "mcp"]),
])
def test_an_installed_brain_is_used_by_absolute_path(monkeypatch, tmp_path, found, expected):
    from types import SimpleNamespace

    from brain_cli.settings import resolve_settings

    monkeypatch.setattr(shutil, "which", lambda name: found if name == "brain" else None)
    settings = resolve_settings(SimpleNamespace(corpus=str(tmp_path)), {"brain.corpus": (str(tmp_path), "--corpus")})
    assert agents.server_command(settings) == [*expected, "--corpus", str(tmp_path.resolve())]
    assert agents.server_command(resolve_settings(SimpleNamespace())) == expected


def test_corpus_from_the_user_config_is_not_repeated(world):
    config = world["home"] / ".config" / "brain" / "brain.toml"
    config.parent.mkdir(parents=True)
    config.write_text(f'[brain]\ncorpus = "{world["notes"]}"\n', encoding="utf-8")
    env = {"PATH": f"{world['bin']}:/usr/bin:/bin", "HOME": str(world["home"]), "PYTHONPATH": str(ROOT / "src"),
           "XDG_CONFIG_HOME": str(world["home"] / ".config")}
    process = subprocess.run([sys.executable, "-m", "brain_cli", "--json", "setup", "codex"], cwd=world["tmp"],
                             env=env, capture_output=True, text=True, encoding="utf-8", check=True)
    assert json.loads(process.stdout)["server"] == ["uvx", "--from", agents.PACKAGE, "brain", "mcp"]
