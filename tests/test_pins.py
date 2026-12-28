"""Every server start uses one pinned commit, so uvx can start from its cache with GitHub unreachable.

A branch, a tag, a short SHA or no ref at all makes uvx fetch on every start, and the server then
fails to start offline or during a GitHub outage.
"""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from brain_cli import agents

ROOT = Path(__file__).resolve().parents[1]
SOURCE = re.compile(r"git\+https://github\.com/snesan821/brain(?:@(?P<ref>[^\s\"'#]*))?")
SHA = re.compile(r"[0-9a-f]{40}")
PINNED = (".claude-plugin/plugin.json", "mcp.json", "src/brain_cli/agents.py")


RELEASE_LINE = re.compile(r'^RELEASE = "(?P<ref>[^"]*)"$', re.MULTILINE)


def pins(text):
    """The ref of every git source in text, None for a source without one, plus agents.py's RELEASE."""
    found = [match.group("ref") for match in SOURCE.finditer(text) if "{RELEASE}" not in match.group(0)]
    return found + [match.group("ref") for match in RELEASE_LINE.finditer(text)]


def pinned(text):
    found = pins(text)
    return bool(found) and all(ref is not None and SHA.fullmatch(ref) for ref in found)


UNPINNED = "brain-notes-cli[mcp] @ git+https://github.com/snesan821/brain"


@pytest.mark.parametrize("package", [
    UNPINNED,
    UNPINNED + "@main",
    UNPINNED + "@" + "v0.2.0",
    UNPINNED + "@" + "a" * 39,
    UNPINNED + "@" + "A" * 40,
    UNPINNED + "@" + "a" * 41,
    "brain-notes-cli[mcp]",
])
def test_the_check_refuses_branches_tags_and_short_or_missing_shas(package):
    assert not pinned(package)


def test_every_server_start_uses_the_release_commit():
    assert SHA.fullmatch(agents.RELEASE)
    plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    codex = json.loads((ROOT / "mcp.json").read_text(encoding="utf-8"))
    starts = {
        "Claude Code plugin": plugin["mcpServers"]["brain"]["args"],
        "Codex plugin": codex["mcpServers"]["brain"]["args"],
        "brain setup": ["--from", agents.PACKAGE, "brain", "mcp"],
    }
    for where, args in starts.items():
        package = args[args.index("--from") + 1]
        assert pinned(package) and pins(package) == [agents.RELEASE], (where, package)


def test_the_pinned_commit_writes_the_same_index_as_this_tree():
    """The command line comes from the newest commit, the plugins from the pinned one. If their rules differ, each refuses the index of the
    other and rebuilds it, and agents see what the newer rules hide. After every change of REDACTION_VERSION: commit, then pin that commit."""
    pinned_store = subprocess.run(["git", "-C", str(ROOT), "show", f"{agents.RELEASE}:src/brain_cli/store.py"], capture_output=True, text=True, timeout=30)
    if pinned_store.returncode:
        pytest.skip("the pinned commit is not here: a shallow clone or no git")
    here = (ROOT / "src/brain_cli/store.py").read_text(encoding="utf-8")
    mark = re.compile(r'^REDACTION_VERSION = "([^"]+)"$', re.MULTILINE)
    assert mark.search(pinned_store.stdout)[1] == mark.search(here)[1], "run scripts/pin-release.sh with the commit that has the new rules"


def test_no_manifest_or_agent_file_names_an_unpinned_source():
    files = {path.relative_to(ROOT).as_posix() for path in ROOT.rglob("*.json")
             if not {"target", "node_modules", ".git"} & set(path.relative_to(ROOT).parts)}
    files.update(PINNED)
    for name in sorted(files):
        text = (ROOT / name).read_text(encoding="utf-8")
        for ref in pins(text):
            assert ref == agents.RELEASE, (name, ref)
    for name in PINNED:
        assert pins((ROOT / name).read_text(encoding="utf-8")), name


@pytest.fixture
def copy(tmp_path):
    for name in (*PINNED, "scripts/pin-release.sh"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, tmp_path / name)
    return tmp_path


def pin(copy, sha, verify=False, path="/usr/bin:/bin", **extra):
    env = {"PATH": path, **extra, **({} if verify else {"BRAIN_PIN_SKIP_VERIFY": "1"})}
    return subprocess.run(["sh", str(copy / "scripts" / "pin-release.sh"), sha], env=env,
                          capture_output=True, text=True, timeout=30)


def test_pin_release_rewrites_every_pin(copy):
    new = "0123456789abcdef" * 2 + "01234567"
    before = {name: (copy / name).read_text(encoding="utf-8") for name in PINNED}
    assert pin(copy, new).returncode == 0
    for name in PINNED:
        after = (copy / name).read_text(encoding="utf-8")
        assert pins(after) == [new] * len(pins(before[name])) and after.count(agents.RELEASE) == 0, name
        assert after == before[name].replace(agents.RELEASE, new), name
    assert json.loads((copy / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]["brain"]["args"][1].endswith(new)
    assert pin(copy, agents.RELEASE).returncode == 0
    assert {name: (copy / name).read_text(encoding="utf-8") for name in PINNED} == before


def test_pin_release_pins_an_unpinned_source(copy):
    for name in (".claude-plugin/plugin.json", "mcp.json"):
        path = copy / name
        path.write_text(path.read_text(encoding="utf-8").replace("@" + agents.RELEASE, "@main"), encoding="utf-8")
    plugin = copy / ".claude-plugin" / "plugin.json"
    plugin.write_text(plugin.read_text(encoding="utf-8").replace("brain@main", "brain"), encoding="utf-8")
    assert pin(copy, agents.RELEASE).returncode == 0
    for name in PINNED:
        assert pins((copy / name).read_text(encoding="utf-8")) == [agents.RELEASE], name


@pytest.mark.parametrize("sha", ["", "main", "v0.2.0", "a" * 39, "A" * 40, "a" * 41, "g" * 40])
def test_pin_release_refuses_anything_but_a_full_sha(copy, sha):
    before = {name: (copy / name).read_bytes() for name in PINNED}
    result = pin(copy, sha)
    assert result.returncode == 2 and "pin-release" in result.stderr + "usage"
    assert {name: (copy / name).read_bytes() for name in PINNED} == before


def test_pin_release_checks_the_commit_exists(copy):
    result = pin(copy, "f" * 40, verify=True)
    assert result.returncode == 1 and "is not a commit in this repository" in result.stderr


def leftovers(copy):
    return sorted(path.name for path in copy.rglob("*.??????") if path.is_file())


def test_pin_release_leaves_no_temporary_file_when_sed_fails(copy, tmp_path):
    tools = tmp_path / "failing-tools"
    tools.mkdir()
    (tools / "sed").write_text("#!/bin/sh\nexit 4\n", encoding="utf-8")
    (tools / "sed").chmod(0o755)
    before = {name: (copy / name).read_bytes() for name in PINNED}
    result = pin(copy, "1" * 40, path=f"{tools}:/usr/bin:/bin")
    assert result.returncode != 0 and leftovers(copy) == []
    assert {name: (copy / name).read_bytes() for name in PINNED} == before


def test_pin_release_changes_nothing_when_a_pin_is_missing(copy):
    agents_file = copy / "src" / "brain_cli" / "agents.py"
    agents_file.write_text(agents_file.read_text(encoding="utf-8").replace("RELEASE = ", "RELEASED = "), encoding="utf-8")
    before = {name: (copy / name).read_bytes() for name in PINNED}
    result = pin(copy, "1" * 40)
    assert result.returncode == 1 and "found no pin to rewrite in src/brain_cli/agents.py" in result.stderr
    assert {name: (copy / name).read_bytes() for name in PINNED} == before and leftovers(copy) == []


@pytest.mark.parametrize("target", ["mcp.json", "agents.py"])
@pytest.mark.parametrize("mode", ["fail", "term"])
def test_pin_release_is_all_or_nothing(copy, tmp_path, target, mode):
    """sed failing on the 2nd or 3rd file, or SIGTERM while it runs, leaves every file as it was."""
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "sed").write_text(
        "#!/bin/sh\nfor last; do :; done\n"
        'case $last in *"$FAIL_ON") if [ "$MODE" = term ]; then kill -TERM $PPID; else exit 4; fi ;; esac\n'
        f'exec {shutil.which("sed")} "$@"\n', encoding="utf-8")
    (tools / "sed").chmod(0o755)
    before = {name: (copy / name).read_bytes() for name in PINNED}
    result = pin(copy, "1" * 40, path=f"{tools}:/usr/bin:/bin", FAIL_ON=target, MODE=mode)
    assert result.returncode != 0 and "pinned to" not in result.stdout
    assert {name: (copy / name).read_bytes() for name in PINNED} == before
    assert leftovers(copy) == []


def test_pin_release_keeps_each_file_mode(copy):
    modes = {name: (copy / name).stat().st_mode for name in PINNED}
    assert pin(copy, "1" * 40).returncode == 0
    assert {name: (copy / name).stat().st_mode for name in PINNED} == modes and leftovers(copy) == []


def test_the_pinned_release_offers_the_tools_the_docs_name(tmp_path):
    """The plugins and brain setup start the pinned commit, not this checkout, so ask that commit what it offers."""
    source = subprocess.run(["git", "archive", agents.RELEASE, "src"], cwd=ROOT, capture_output=True)
    if source.returncode:
        pytest.skip("needs the repository's history")
    subprocess.run(["tar", "x", "-C", tmp_path], input=source.stdout, check=True)
    ask = ("import json, types\nfrom brain_cli import mcp_server, settings\n"
           "s = settings.resolve_settings(types.SimpleNamespace(corpus='.', database='x.sqlite3', config=None))\n"
           "specs = mcp_server.Brain(s).specs\nprint(json.dumps([list(specs), sorted(specs['recall'][2]['properties'])]))")
    env = {"PYTHONPATH": str(tmp_path / "src"), "HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}
    done = subprocess.run([sys.executable, "-c", ask], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [["recall", "remember", "sync"], ["after", "every", "open", "request", "since", "topics", "until"]]
