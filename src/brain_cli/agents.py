"""brain setup: print, or run with --apply, each agent's own command to register brain mcp.

It never edits an agent's config files. --apply only runs the agent's own CLI.
"""

import importlib.util
import json
import os
import shlex
import sys

from .redact import redact_text

AGENTS = ("claude", "codex", "gemini", "cursor")
# The commit that both plugins and brain setup start the server from. With a full commit SHA, uvx
# starts from its cache when GitHub is unreachable; a branch or tag makes it fetch on every start.
# Change it only with scripts/pin-release.sh, which rewrites every pin at once.
RELEASE = "32141d65cc53c3b6f2650a779abe068060267386"
PACKAGE = f"brain-notes-cli[mcp] @ git+https://github.com/snesan821/brain@{RELEASE}"


def server_command(settings):
    """The command an agent runs to start the server, with --corpus when the agent might not find it."""
    import shutil  # imported here, like subprocess below, so other commands start faster

    installed = shutil.which("brain")
    ephemeral = installed is None or any(part in installed for part in ("/uv/archive-v", "/.cache/uv/", "/tmp/"))
    command = ["uvx", "--from", PACKAGE, "brain", "mcp"] if ephemeral else [os.path.abspath(installed), "mcp"]
    corpus = settings.source("brain.corpus")
    if corpus["source"] in ("flag", "env", "project"):
        command += ["--corpus", str(settings.corpus)]
    return command


def registration(agent, server):
    if agent == "claude":
        return ["claude", "mcp", "add", "-s", "user", "brain", "--", *server]
    if agent == "codex":
        return ["codex", "mcp", "add", "brain", "--", *server]
    if agent == "gemini":
        # Gemini CLI reads flags after the command unless "--" comes first.
        rest = server[1:]
        return ["gemini", "mcp", "add", "-s", "user", "brain", server[0], *(["--"] if rest else []), *rest]
    return None


def cursor_snippet(server):
    return {"mcpServers": {"brain": {"command": server[0], "args": server[1:]}}}


def setup(settings, which="all", apply=False):
    import shutil
    import subprocess

    server = server_command(settings)
    chosen = AGENTS if which == "all" else (which,)
    notes = []
    if importlib.util.find_spec("mcp") is None and server[0] != "uvx":
        notes.append("this brain has no MCP SDK; first run: uv tool install --force '" + PACKAGE + "'")
    if settings.source("brain.corpus")["source"] == "default":
        notes.append("no notes folder is configured, so brain mcp uses ./notes in the agent's folder; "
                     "run brain init DIR to set one for every agent")
    agents = []
    for agent in chosen:
        executable = shutil.which("cursor-agent") if agent == "cursor" else shutil.which(agent)
        entry = {"agent": agent, "found": executable is not None, "command": registration(agent, server),
                 "applied": False, "exit_code": None, "output": None}
        if agent == "cursor":
            entry["mcp_json"] = cursor_snippet(server)
        if apply and executable is not None and entry["command"] is not None:
            try:
                done = subprocess.run(entry["command"], capture_output=True, text=True, timeout=120,
                                      stdin=subprocess.DEVNULL)
                entry.update(applied=True, exit_code=done.returncode,
                             output=redact_text(done.stdout + done.stderr)[0].strip()[-2000:])
            except (OSError, subprocess.TimeoutExpired) as error:
                entry.update(applied=True, exit_code=-1, output=str(error))
        agents.append(entry)
    return {"server": server, "agents": agents, "notes": notes}


def display(payload, line):
    for entry in payload["agents"]:
        agent = entry["agent"]
        if entry["command"] is None:
            snippet = json.dumps(entry["mcp_json"], indent=2)
            where = "found" if entry["found"] else "not found on PATH"
            print(f"{agent} ({where}): add this to ~/.cursor/mcp.json yourself:\n{snippet}")
        elif not entry["found"]:
            print(f"{agent}: not found on PATH")
        elif entry["applied"]:
            print(f"{agent}: ran {line(shlex.join(entry['command']))} (exit {entry['exit_code']})")
            if entry["output"]:
                print(f"  {line(entry['output'])}")
        else:
            print(f"{agent}: {line(shlex.join(entry['command']))}")
    for note in payload["notes"]:
        print(f"note: {line(note)}", file=sys.stderr)
