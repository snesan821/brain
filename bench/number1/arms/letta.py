"""Letta (Letta Code, local backend, no account): the two places where its docs keep a history.

  letta.py load HISTORY | mcp HISTORY | start | stop     (no service: start and stop do nothing)
Chats become conversations of one local agent (searched with `letta messages search`). All notes also go into the agent's
memory folder (MemFS), searched with Letta's own memfs-search mod; its semantic mode uses QMD with a local embedding model.
No language model reads the history: `letta dream`, which would, only accepts a model behind a network address.
"""
import base64
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != HERE] + [str(HERE.parent)]
RUN = Path(os.environ.get("NUMBER1_RUN", "number1-run")).resolve()
TOOL, STORE = RUN / "tools/letta", RUN / "stores/letta"
PYTHON, NODE = TOOL / "venv/bin/python", TOOL / "npmroot/node_modules"
LETTA, QMD = NODE / ".bin/letta", NODE / ".bin/qmd"
THREADS = os.environ.get("ARM_THREADS", "1")
MOD = """import(process.argv[1]).then(async (mod) => { let tool; mod.default({capabilities: {tools: true}, tools: {register: (t) => { tool = t; }}});
if (process.argv[2] === "describe") { console.log(JSON.stringify({description: tool.description, parameters: tool.parameters})); return; }
const out = await tool.run({args: JSON.parse(process.argv[2]), memfs: {memoryDir: process.env.MEMORY_DIR}});
console.log(typeof out === "string" ? out : out.content); });"""


def agent(history):
    file = STORE / history / "agent.txt"
    return file.read_text() if file.exists() else ""


def environment(history):
    folder = STORE / history
    return {**os.environ, "HOME": str(folder / "home"), "XDG_CACHE_HOME": str(folder / "cache"), "XDG_CONFIG_HOME": str(folder / "config"),
            "LETTA_LOCAL_BACKEND_DIR": str(folder / "backend"), "LETTA_AGENT_ID": agent(history), "MEMORY_DIR": str(folder / "backend/memfs" / agent(history) / "memory"),
            "LETTA_CODE_TELEM": "0", "DO_NOT_TRACK": "1", "DISABLE_AUTOUPDATER": "1", "NO_COLOR": "1", "QMD_FORCE_CPU": "1", "QMD_EMBED_PARALLELISM": "1", "QMD_THREADS": THREADS,
            # QMD has no setting for threads: QMD_THREADS is our one-line change in its dist/llm.js (threadsPerContext).
            "CUDA_VISIBLE_DEVICES": "", "PATH": f"{NODE / '.bin'}:/usr/bin:/bin"}


def run(history, *command, timeout=120, check=True):
    done = subprocess.run([str(c) for c in command], env=environment(history), cwd=STORE / history, capture_output=True, text=True, timeout=timeout)
    if check and done.returncode:
        raise RuntimeError(f"{command[0]}: {(done.stderr or done.stdout)[-600:]}")
    return done.stdout.strip() or done.stderr.strip()


def write(file, value):
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(value if isinstance(value, str) else json.dumps(value))


def conversation(backend, owner, doc):
    """One chat note as one conversation, in the transcript format of Letta's local backend."""
    key = f"local-conv-{doc['id']}"
    folder = backend / "conversations" / base64.urlsafe_b64encode(f"conversation:{key}".encode()).decode().rstrip("=")
    start = datetime.fromisoformat(doc["date"]).replace(tzinfo=timezone.utc)
    rows, parent, last = [dict(type="session", version=3, id=key, timestamp=stamp(start), cwd="/")], None, start
    for number, (speaker, at, text) in enumerate(doc["turns"]):
        clock = re.search(r"(\d{1,2}):(\d\d)", at or "")
        when = start.replace(hour=int(clock[1]), minute=int(clock[2])) if clock and int(clock[1]) < 24 else start + timedelta(hours=12)
        last = max(when, last + timedelta(seconds=1))
        ms = int(last.timestamp() * 1000)
        ident = f"message-{doc['id']}-{number:04d}"
        assistant = speaker.lower() == "assistant"
        said = text if speaker.lower() in ("assistant", "user") else f"{speaker}: {text}"
        message = dict(id=ident, role="assistant" if assistant else "user", content=[dict(type="text", text=said)], timestamp=ms,
                       metadata=dict(created_at=stamp(last), agent_id=owner, conversation_id=key))
        if assistant:
            zero = dict(input=0, output=0, cacheRead=0, cacheWrite=0)
            message.update(api="anthropic-messages", provider="anthropic", model="imported", stopReason="stop",
                           usage=dict(zero, totalTokens=0, cost=dict(zero, total=0)))
        rows.append(dict(type="message", id=ident, parentId=parent, timestamp=stamp(last), message=message))
        parent = ident
    write(folder / "conversation.json", dict(id=key, agent_id=owner, archived=False, archived_at=None, created_at=stamp(start), updated_at=stamp(last),
                                             last_message_at=stamp(last), summary=doc["title"], in_context_message_ids=[]))
    write(folder / "manifest.json", dict(schema_version=2, message_format="pi-session-entry-jsonl", provider_stack="pi-ai", created_at=stamp(start)))
    write(folder / "messages.jsonl", "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))


def stamp(when):
    return when.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def load(history):
    began = time.time()
    (STORE / f"{history}.json").unlink(missing_ok=True)
    source, folder = RUN / "corpora" / history, STORE / history
    docs = [json.loads(line) for line in (source / "docs.jsonl").open()]
    meta = json.loads((source / "meta.json").read_text())
    for sub in ("home", "cache/qmd", "config"):
        (folder / sub).mkdir(parents=True, exist_ok=True)
    (TOOL / "models").mkdir(exist_ok=True)  # one download of the embedding model for all histories
    if not (folder / "cache/qmd/models").exists():
        (folder / "cache/qmd/models").symlink_to(TOOL / "models")
    if not agent(history):
        made = run(history, LETTA, "--backend", "local", "agents", "create", "--name", "History", "--personality", "blank", "--model", "anthropic/claude-haiku-5-5")
        write(folder / "agent.txt", json.loads(made)["id"])
    owner = agent(history)
    backend, memory = folder / "backend", folder / "backend/memfs" / owner / "memory"
    months = {}
    for doc in docs:
        if doc["turns"]:
            conversation(backend, owner, doc)
        month, day = doc["date"][:7], doc["date"]
        name = f"{day}-{doc['id']}-{re.sub(r'[^a-z0-9]+', '-', doc['title'].removeprefix(day).lower()).strip('-')[:50]}.md"
        title = json.dumps((doc["title"] if doc["title"].startswith(day) else f"{day} {doc['title']}")[:200], ensure_ascii=False)
        body = re.sub(r"\A---\n.*?\n---\n", "", doc["text"], count=1, flags=re.S)
        write(memory / "history" / month / name, f"---\nname: {day}-{doc['id']}\ndescription: {title}\n---\n\n{body}")
        months.setdefault(month, []).append(f"- `{name}`: {doc['title'][:120]}")
    for month, lines in months.items():
        write(memory / "history" / month / "MEMORY.md", f"# Notes of {month}, oldest first\n\n" + "\n".join(lines) + "\n")
    write(memory / "history/MEMORY.md", f"# History\n\n{meta['about']}\n\n" + "\n".join(f"- `{m}/`: {len(x)} notes" for m, x in months.items()) + "\n")
    write(memory / "MEMORY.md", f"# Memory\n\n- `persona.md`, `human.md`: empty starters\n- `history/`: {meta['about']} {len(docs)} dated notes, one folder per month.\n")
    run(history, "/usr/bin/git", "init", "-q", memory)
    run(history, "/usr/bin/git", "-C", memory, "add", "-A")
    run(history, "/usr/bin/git", "-C", memory, "-c", "user.name=letta", "-c", "user.email=letta@localhost", "commit", "-qm", "import history", check=False)
    if "memory" not in run(history, QMD, "collection", "list", check=False):
        run(history, QMD, "collection", "add", memory, "--name", "memory", timeout=3600)
    run(history, QMD, "update", timeout=3600)
    embed = os.environ.get("LETTA_EMBED", "1") == "1"  # slow on a CPU: without it memfs_search has its keyword mode only
    embed and print(run(history, QMD, "embed", "--timeout", "0", timeout=48 * 3600)[-300:])
    write(STORE / f"{history}.json", dict(
        tool="letta", version=run(history, LETTA, "--version"), history=history, notes=len(docs), seconds=round(time.time() - began), llm_calls=0,
        llm_input_tokens=0, llm_output_tokens=0, settings=dict(
            backend="local", conversations=sum(bool(d["turns"]) for d in docs), memfs="all notes", dream="not run", message_search="fts (the only local mode)",
            memfs_search=json.loads((NODE / "@letta-ai/memfs-search/package.json").read_text())["version"],
            qmd=json.loads((NODE / "@tobilu/qmd/package.json").read_text())["version"], embedder="embeddinggemma-300M-Q8_0 (default of QMD)" if embed else None)))


def serve(history):
    from mcp.server.mcpserver import MCPServer

    meta = json.loads((RUN / "corpora" / history / "meta.json").read_text())
    memory = Path(environment(history)["MEMORY_DIR"])
    chats = meta["kind"] != "notes"
    embed = json.loads((STORE / f"{history}.json").read_text())["settings"]["embedder"]
    mod = json.loads(run(history, "node", "-e", MOD, NODE / "@letta-ai/memfs-search/mods/index.mjs", "describe"))
    fields = mod["parameters"]["properties"]
    server = MCPServer("letta", instructions=(
        "Letta agent memory. MemFS is the long-term memory: Markdown files with YAML frontmatter; directories have a MEMORY.md index that acts as a "
        "signpost to the right file. " + ("Conversation-history search is separate from MemFS: local search is transcript-backed full-text search. Prefer "
                                          "distinctive keywords, exact strings, quoted phrases, and date bounds when possible." if chats else "")))

    def letta(*options):
        rows = json.loads(run(history, LETTA, "--backend", "local", "messages", *options))
        keep = ("message_id", "id", "message_type", "created_at", "date", "conversation_id", "content")
        short = [{k: v for k, v in row.items() if k in keep and not (k == "id" and "message_id" in row) and not (k == "date" and "created_at" in row)}
                 for row in rows]
        for row in short:
            if isinstance(row.get("content"), list):
                row["content"] = "\n".join(part.get("text", "") for part in row["content"])
        return json.dumps(short, ensure_ascii=False, indent=1)

    def options(**given):
        return [part for key, value in given.items() if value not in (None, "") for part in (f"--{key.replace('_', '-')}", str(value))]

    def messages_search(query: str, start_date: str | None = None, end_date: str | None = None, conversation: str | None = None, limit: int = 10) -> str:
        return letta("search", "--compact", *options(query=query, start_date=start_date, end_date=end_date, conversation=conversation, limit=limit))

    def messages_list(conversation: str, before: str | None = None, after: str | None = None, order: str = "desc", limit: int = 10) -> str:
        return letta("list", *options(conversation=conversation, before=before, after=after, order=order, limit=limit))

    def memfs_search(query: str = "", mode: str = "keyword", limit: int = 8, files_only: bool = False, full: bool = False) -> str:
        return run(history, "node", "-e", MOD, NODE / "@letta-ai/memfs-search/mods/index.mjs",
                   json.dumps(dict(query=query, mode=mode, limit=limit, files_only=files_only, full=full)))[:48000]

    def memfs_read(path: str = "MEMORY.md") -> str:
        target = (memory / re.sub(r"^qmd://memory/", "", path).lstrip("/")).resolve()
        if not target.is_relative_to(memory.resolve()) or ".git" in target.parts:
            return "Not a memory file."
        if target.is_dir():
            return "\n".join(sorted(p.name + "/" * p.is_dir() for p in target.iterdir() if p.name != ".git"))
        if not target.exists():  # QMD writes paths in its own, simplified spelling
            wanted = re.sub(r"[^a-z0-9]+", "", path.lower().split("/")[-1])
            target = next((p for p in memory.rglob("*.md") if re.sub(r"[^a-z0-9]+", "", p.name.lower()) == wanted), target)
        return target.read_text()[:48000] if target.exists() else "No such memory file."

    if chats:
        server.add_tool(messages_search, description=(
            "Search through past conversations (letta messages search). Results have short previews; to expand, use messages_list with the conversation "
            "and message id.\n\nquery: Search query. start_date: Filter messages after this date (ISO format). end_date: Filter messages before this date "
            "(ISO format). conversation: Conversation ID to search. limit: Max results (default: 10)."))
        server.add_tool(messages_list, description=(
            "Expand around a found message by ID cursor (letta messages list): the full messages of one conversation.\n\nconversation: Conversation ID to "
            "list. before: Get messages before this ID. after: Get messages after this ID. order: asc or desc (default: desc = newest first). limit: Max "
            "results (default: 10)."))
    server.add_tool(memfs_search, description=mod["description"] + "\n\n" + " ".join(
        f"{k}: {v['description']}" for k, v in fields.items() if k != "action") + (
        " mode is keyword, semantic or hybrid; QMD is installed and indexed." if embed else " QMD is not installed: only mode keyword works."))
    server.add_tool(memfs_read, description="Read one memory file by its path in the memory folder, or list a folder. MEMORY.md is the root index.")
    server.run("stdio")


def main():
    command, history = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None
    if command in ("start", "stop"):
        return
    if command == "mcp":
        print(json.dumps({"command": str(PYTHON), "args": [str(Path(__file__).resolve()), "serve", history], "env": {}}))
    elif Path(sys.prefix) != TOOL / "venv":
        os.execv(PYTHON, [str(PYTHON), *sys.argv])
    else:
        dict(load=load, serve=serve)[command](history)


main()
