"""Honcho (plastic-labs): its own server and deriver on a private Postgres with pgvector, and its own MCP server, read tools only.

  honcho.py load HISTORY | mcp HISTORY | start | stop
Each history is one workspace with one session: every speaker is a peer, messages keep their dates. The deriver reads the
messages in large batches and writes conclusions about the peers; Claude Haiku is plugged in as an in-process model backend.
"""
import asyncio
import contextvars
import fcntl
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != HERE] + [str(HERE.parent)]
RUN = Path(os.environ.get("NUMBER1_RUN", "number1-run")).resolve()
TOOL, STORE = RUN / "tools/honcho", RUN / "stores/honcho"
PYTHON, SOURCE = TOOL / "venv/bin/python", TOOL / "src"
PG = TOOL / "venv/lib/python3.12/site-packages/pixeltable_pgserver/pginstall/bin"
API_PORT, PG_PORT, OFFICIAL_PORT, MCP_PORT = 18120, 18121, 18122, 18123
BATCH_TOKENS = os.environ.get("HONCHO_BATCH_TOKENS", "8192")  # per deriver call; its default is 1024, its maximum 16384
CHAT = os.environ.get("HONCHO_CHAT", "0") == "1"  # chat and workspace_chat call a language model for every question
DREAM = os.environ.get("HONCHO_DREAM", "1") == "1"  # one consolidation pass per speaker at the end of loading
# The local model in Honcho's docs (contributing/changing-embeddings). "...-v1.5-Q", its 8-bit form, takes half the time; one choice for all histories.
EMBEDDER = os.environ.get("HONCHO_EMBEDDER", "nomic-ai/nomic-embed-text-v1.5")
THREADS = os.environ.get("ARM_THREADS", "1")
MODELS = ("DERIVER_MODEL_CONFIG", "SUMMARY_MODEL_CONFIG", "DREAM_DEDUCTION_MODEL_CONFIG", "DREAM_INDUCTION_MODEL_CONFIG",
          *(f"DIALECTIC_LEVELS__{level}__MODEL_CONFIG" for level in ("minimal", "low", "medium", "high", "max")))
ENV = dict(HOME=str(TOOL / "home"), XDG_CACHE_HOME=str(TOOL / "home/.cache"), HF_HOME=str(TOOL / "hf"), FASTEMBED_CACHE_PATH=str(TOOL / "fastembed"),
           TIKTOKEN_CACHE_DIR=str(TOOL / "tiktoken"), CUDA_VISIBLE_DEVICES="", OMP_NUM_THREADS=THREADS, HF_HUB_DISABLE_TELEMETRY="1",
           PYTHON_DOTENV_DISABLED="1", HONCHO_CONFIG_TOML_DISABLED="1", TELEMETRY_ENABLED="false", METRICS_ENABLED="false", SENTRY_ENABLED="false",
           LANGFUSE_TRACING_ENABLED="false", DO_NOT_TRACK="1", LOG_LEVEL="WARNING", AUTH_USE_AUTH="false", CACHE_ENABLED="false",
           DB_CONNECTION_URI=f"postgresql+psycopg://localhost:{PG_PORT}/honcho?user=honcho", LLM_OPENAI_API_KEY="unused",
           EMBEDDING_VECTOR_DIMENSIONS="768", EMBEDDING_MODEL_CONFIG__TRANSPORT="openai", EMBEDDING_MODEL_CONFIG__MODEL="nomic-embed-text",
           EMBEDDING_MODEL_CONFIG__DIMENSIONS_MODE="never", EMBEDDING_MODEL_CONFIG__MAX_BATCH_SIZE="32",
           DERIVER_WORKERS="8", DERIVER_POLLING_STARTUP_JITTER_SECONDS="0", DERIVER_POLLING_SLEEP_MAX_INTERVAL_SECONDS="5",
           DERIVER_REPRESENTATION_BATCH_TARGET_INPUT_TOKENS=BATCH_TOKENS, DERIVER_REPRESENTATION_BATCH_WORK_UNIT_TARGET_TOKENS=BATCH_TOKENS,
           DERIVER_REPRESENTATION_BATCH_MAX_AGE_SECONDS="60", DERIVER_MODEL_CONFIG__MAX_OUTPUT_TOKENS="16000",
           VECTOR_STORE_RECONCILIATION_INTERVAL_SECONDS="30", SUMMARY_ENABLED="false", DREAM_ENABLED="true" if DREAM else "false", ORGANIZER_MODEL_ENABLED="false",
           **{f"{name}__{key}": value for name in MODELS for key, value in (("TRANSPORT", "openai"), ("MODEL", "claude-haiku-5-5"))},
           HONCHO_API_URL=f"http://localhost:{API_PORT}", HOST="localhost", PORT=str(OFFICIAL_PORT), MCP_SESSION_MAX="2000", MCP_SESSION_MAX_PER_KEY="2000")


def listening(port):
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("localhost", port)) == 0


def alive(name):
    file = STORE / "pids"
    for line in file.read_text().splitlines() if file.exists() else []:
        pid, this = line.split()
        if this == name and Path(f"/proc/{pid}/cmdline").exists() and Path(f"/proc/{pid}/cmdline").read_bytes():
            return True


def spawn(name, command, port=None, cwd=STORE, seconds=180):
    if listening(port) if port else alive(name):
        return
    with (STORE / f"{name}.log").open("a") as log:
        process = subprocess.Popen(["nice", "-n", "15", *map(str, command)], stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True,
                                   env={**os.environ, **ENV}, cwd=cwd)
    with (STORE / "pids").open("a") as pids:
        print(process.pid, name, file=pids)
    for _ in range(seconds * 4 if port else 0):
        if listening(port):
            return
        if process.poll() is not None:
            break
        time.sleep(0.25)
    if port:
        raise SystemExit(f"{name} did not start, see {STORE}/{name}.log")


def start(*wanted):
    STORE.mkdir(parents=True, exist_ok=True)
    with (STORE / "start.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data, env = STORE / "pg", {**os.environ, **ENV}
        fresh = not (data / "PG_VERSION").exists()
        if fresh:
            subprocess.run([PG / "initdb", "-D", data, "-U", "honcho", "-A", "trust", "-E", "UTF8", "--locale=C.UTF-8"], check=True, env=env, stdout=subprocess.DEVNULL)
        spawn("postgres", [PG / "postgres", "-D", data, "-p", PG_PORT, "-c", "listen_addresses=localhost", "-k", STORE, "-c", "max_connections=200", "-c", "timezone=UTC",
                           "-c", "shared_buffers=512MB"], PG_PORT)
        if fresh:
            for _ in range(40):
                if not subprocess.run([PG / "createdb", "-h", "localhost", "-p", str(PG_PORT), "-U", "honcho", "honcho"], env=env).returncode:
                    break
                time.sleep(0.5)
            with (STORE / "setup.log").open("w") as log:
                for step in (["scripts/provision_db.py"], ["scripts/configure_embeddings.py", "--yes"]):
                    subprocess.run([PYTHON, *step], cwd=SOURCE, env=env, check=True, stdout=log, stderr=log)
        for name in wanted:
            if name == "official":
                spawn(name, [TOOL / "bunroot/node_modules/.bin/bun", "src/http.ts"], OFFICIAL_PORT, cwd=SOURCE / "mcp")
            else:
                spawn(name, [PYTHON, __file__, name], dict(api=API_PORT, tools=MCP_PORT).get(name), cwd=SOURCE)


def stop():
    file = STORE / "pids"
    for line in reversed(file.read_text().splitlines() if file.exists() else []):
        pid, name = line.split()
        command = Path(f"/proc/{pid}/cmdline")
        if command.exists() and any(mark in command.read_bytes() for mark in (b"honcho.py", b"src/http.ts", b"postgres")):
            os.kill(int(pid), signal.SIGINT if name == "postgres" else signal.SIGTERM)  # SIGINT is Postgres's fast, clean shutdown
            for _ in range(240):
                if not command.exists() or not command.read_bytes():
                    break
                time.sleep(0.25)
    file.unlink(missing_ok=True)


# ---- inside Honcho's own processes: the local embedder and the Claude backend ----

def plug_in(warm=False):
    sys.path.insert(0, str(SOURCE))
    from types import SimpleNamespace

    from fastembed import TextEmbedding

    import claude_cli
    import src.embedding_client as embedding
    import src.llm
    import src.llm.registry
    from src.llm.backend import CompletionResult, StreamChunk, ToolCallResult

    workspace = contextvars.ContextVar("workspace", default="unknown")
    model, lock = TextEmbedding(EMBEDDER, threads=int(THREADS)) if warm else None, asyncio.Lock()

    class LocalEmbeddings:
        async def create(self, *, input, **_):
            nonlocal model
            async with lock:
                if model is None:
                    model = await asyncio.to_thread(TextEmbedding, EMBEDDER, threads=int(THREADS))
                vectors = await asyncio.to_thread(lambda: [v.tolist() for v in model.embed([t or " " for t in input], batch_size=1)])
            return SimpleNamespace(data=[SimpleNamespace(embedding=v) for v in vectors])

    before = embedding._EmbeddingClient.__init__

    def init(self, *args, **kwargs):
        before(self, *args, **kwargs)
        self.client = SimpleNamespace(embeddings=LocalEmbeddings())
    embedding._EmbeddingClient.__init__ = init

    class Claude:
        async def complete(self, *, model, messages, max_tokens, tools=None, tool_choice=None, response_format=None, **_):
            system = "\n\n".join(m["content"] for m in messages if m["role"] in ("system", "developer"))
            rest = [m for m in messages if m["role"] not in ("system", "developer")]
            prompt = rest[0]["content"] if len(rest) == 1 and isinstance(rest[0]["content"], str) else "\n\n".join(
                f"[{m['role']}]\n" + (m["content"] if isinstance(m.get("content"), str) and not m.get("tool_calls") else
                                      json.dumps({k: v for k, v in m.items() if k != "role"}, ensure_ascii=False)) for m in rest)
            tag = f"honcho-{workspace.get()}"
            if tools and tool_choice != "none":
                functions = [t.get("function", t) for t in tools]
                system += ("\n\nThe tools named here are not tools of this session, never call them directly: write each call as an item of tool_calls in your "
                           "structured reply, a program then runs them in order and gives you their results as [tool] messages in the next turn. What "
                           "you write in text changes nothing. Your turn: reply with one or more tool_calls. Only when the work is done, reply with an empty list and your final "
                           "answer in text. Tools:\n" + json.dumps(functions, ensure_ascii=False))
                first = not any(m["role"] == "tool" for m in rest)
                schema = {"type": "object", "required": ["text", "tool_calls"], "properties": {"text": {"type": "string"}, "tool_calls": {
                    "type": "array", "minItems": 1 if tool_choice in ("required", "any") or first else 0, "items": {"type": "object", "required": ["name", "arguments"], "properties": {
                        "name": {"enum": [f["name"] for f in functions]}, "arguments": {"type": "object"}}}}}}
                reply = await asyncio.to_thread(claude_cli.ask, system, prompt, tag=tag, schema=schema)
                if os.environ.get("HONCHO_DEBUG"):
                    print("TOOLS", tool_choice, json.dumps(reply, ensure_ascii=False)[:1500], file=sys.stderr, flush=True)
                made = [ToolCallResult(id=f"call_{time.time_ns()}_{i}", name=c["name"], input=c["arguments"]) for i, c in enumerate(reply["tool_calls"])]
                return CompletionResult(content=reply["text"], tool_calls=made, finish_reason="tool_calls" if made else "stop", output_tokens=1)
            if isinstance(response_format, type):
                reply = await asyncio.to_thread(claude_cli.ask, system, prompt, tag=tag, schema=response_format.model_json_schema())
                return CompletionResult(content=response_format.model_validate(reply), output_tokens=1)
            return CompletionResult(content=await asyncio.to_thread(claude_cli.ask, system, prompt, tag=tag), output_tokens=1)

        async def stream(self, **options):
            done = await self.complete(**options)
            yield StreamChunk(content=done.content)
            yield StreamChunk(is_done=True, finish_reason="stop", output_tokens=1)

    call = src.llm.honcho_llm_call

    async def named(*args, telemetry=None, **kwargs):
        workspace.set(getattr(telemetry, "workspace_name", None) or "unknown")
        return await call(*args, telemetry=telemetry, **kwargs)
    return dict(backend_for_provider=lambda provider, client: Claude(), honcho_llm_call=named)


def replace(names):
    for module in [m for n, m in list(sys.modules.items()) if n == "src" or n.startswith("src.")]:
        for name, value in names.items():
            if hasattr(module, name):
                setattr(module, name, value)


def api():
    names = plug_in(warm=True)
    import uvicorn

    from src.main import app
    replace(names)
    uvicorn.run(app, host="localhost", port=API_PORT, log_level="warning")


def deriver():
    names = plug_in()
    from src.deriver.__main__ import run_deriver, setup_logging
    setup_logging()
    replace(names)
    asyncio.run(run_deriver())


def tools():
    """In front of Honcho's MCP server: passes its read tools through, with the workspace fixed by the address."""
    import uvicorn
    from mcp import ClientSession, types
    from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
    from mcp.server.lowlevel import Server

    hidden = {"list_workspaces", "list_dreams", "get_dream", "get_queue_status", "get_receipt", "list_scopes", "get_scope_sessions", "get_scope_status",
              "get_metadata"} | (set() if CHAT else {"chat", "workspace_chat"})
    # Their own limit parameters, where the default returns more than 12,000 characters.
    chats = dict(get_session_messages=dict(size=15), list_conclusions=dict(size=30), get_session_context=dict(tokens=2000))
    notes = dict(chats, get_session_messages=dict(size=3), search=dict(message_limit=3))  # there one message is a whole note

    async def upstream(act):  # it wants a bearer header even when Honcho's sign-in is off, as here; any word will do
        async with (create_mcp_http_client(headers={"Authorization": "Bearer local"}) as web,
                    streamable_http_client(f"http://localhost:{OFFICIAL_PORT}/mcp", http_client=web) as streams, ClientSession(*streams[:2]) as session):
            await session.initialize()
            return await act(session)

    async def list_tools(ctx, params):
        listed = (await upstream(lambda s: s.list_tools())).tools
        kept = [t for t in listed if t.annotations and t.annotations.read_only_hint and t.name not in hidden]
        for tool in kept:
            tool.input_schema["properties"].pop("workspace_id", None)
            tool.input_schema["required"] = [r for r in tool.input_schema.get("required", []) if r != "workspace_id"]
        return types.ListToolsResult(tools=kept)

    async def call_tool(ctx, params):
        allowed = {t.name for t in (await list_tools(ctx, None)).tools}
        if params.name not in allowed:
            return types.CallToolResult(content=[types.TextContent(type="text", text="Unknown tool")], is_error=True)
        history = ctx.request.scope["history"]
        kind = json.loads((RUN / "corpora" / history / "meta.json").read_text())["kind"]
        given = {**(notes if kind == "notes" else chats).get(params.name, {}), **(params.arguments or {}), "workspace_id": history}
        return await upstream(lambda s: s.call_tool(params.name, given))

    server = Server("honcho", on_list_tools=list_tools, on_call_tool=call_tool, instructions=(
        "Honcho keeps a model of the people and agents in a conversation (\"peers\") and answers questions about them. Reads are near-instant: search, "
        "get_representation, get_peer_context, query_conclusions, list_conclusions. Conclusions are facts and observations that Honcho derives from "
        "conversations; a representation is a formatted text summary built from a peer's conclusions."))
    inner = server.streamable_http_app(stateless_http=True, json_response=True, host="localhost")

    async def app(scope, receive, send):
        if scope["type"] == "http":
            _, history, *rest = scope["path"].split("/")
            path = "/" + "/".join(rest)
            scope = dict(scope, path=path, raw_path=path.encode(), history=history)
        await inner(scope, receive, send)
    uvicorn.run(app, host="localhost", port=MCP_PORT, log_level="warning")


# ---- loading, over Honcho's own HTTP API ----

def request(method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    call = urllib.request.Request(f"http://localhost:{API_PORT}/v3{path}", data=data, method=method, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(call, timeout=600) as reply:
        return json.loads(reply.read() or "null")


def messages(docs):
    for doc in docs:
        start, last = datetime.fromisoformat(doc["date"]).replace(tzinfo=timezone.utc), None
        for speaker, at, text in doc["turns"] or [["notes", "", f"{doc['title'] if doc['title'].startswith(doc['date']) else doc['date'] + ' ' + doc['title']}\n\n{doc['text']}"]]:
            clock = re.search(r"(\d{1,2}):(\d\d)", at or "")
            when = start.replace(hour=int(clock[1]), minute=int(clock[2])) if clock and int(clock[1]) < 24 else start + timedelta(hours=12)
            last = max(when, last + timedelta(seconds=1)) if last else when
            for part in range(0, max(len(text), 1), 24000):
                yield dict(peer_id=re.sub(r"[^A-Za-z0-9_-]+", "_", speaker) or "unknown", content=text[part:part + 24000], created_at=last.isoformat(),
                           metadata=dict(note=doc["id"], title=doc["title"][:200]))


def load(history):
    began = time.time()
    source, state_file = RUN / "corpora" / history, STORE / history / "state.json"
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state = json.loads(state_file.read_text()) if state_file.exists() else dict(sent=0, seconds=0)
    before = state["seconds"]
    (STORE / f"{history}.json").unlink(missing_ok=True)
    docs = [json.loads(line) for line in (source / "docs.jsonl").open()]
    todo = list(messages(docs))
    start("api")
    base = f"/workspaces/{history}"
    request("POST", "/workspaces", dict(id=history))
    peers = sorted({m["peer_id"] for m in todo})
    for peer in peers:
        request("POST", f"{base}/peers", dict(id=peer))
    request("POST", f"{base}/sessions", dict(id="history", peers={p: dict(observe_me=p.lower() != "assistant", observe_others=False) for p in peers}))
    while state["sent"] < len(todo):  # everything first, then the deriver: so that its batches are full
        batch = todo[state["sent"]:state["sent"] + 100]
        request("POST", f"{base}/sessions/history/messages", dict(messages=batch))
        state.update(sent=state["sent"] + len(batch), seconds=round(before + time.time() - began))
        state_file.write_text(json.dumps(state))
    print(f"{history}: {len(todo)} messages stored in {time.time() - began:.0f} s", flush=True)
    start("deriver")

    def unembedded():  # the API embeds what it can at once, the deriver's reconciler does the rest later
        import psycopg
        with psycopg.connect(ENV["DB_CONNECTION_URI"].replace("+psycopg", "")) as db:
            return db.execute("SELECT count(*) FROM message_embeddings WHERE workspace_name = %s AND embedding IS NULL", [history]).fetchone()[0]

    def wait(shown=None):
        while True:
            status = request("GET", f"{base}/queue/status")
            now = (*(status[k] for k in ("completed_work_units", "in_progress_work_units", "pending_work_units", "failed_work_units")), unembedded())
            state_file.write_text(json.dumps(dict(state, seconds=round(before + time.time() - began))))
            if now != shown:
                print(f"{history}: {time.time() - began:.0f} s, done {now[0]}, running {now[1]}, waiting {now[2]}, failed {now[3]}, "
                      f"messages without embedding {now[4]}", flush=True)
            if not now[1] and not now[2] and not now[4]:
                return now
            shown = now
            time.sleep(5)
    end = wait()
    if DREAM and not state.get("dreamed"):
        for peer in peers:
            if peer.lower() != "assistant":
                request("POST", f"{base}/schedule_dream", dict(observer=peer, observed=peer, dream_type="omni"))
        time.sleep(5)
        end = wait()
        state["dreamed"] = True
        state_file.write_text(json.dumps(dict(state, seconds=round(before + time.time() - began))))
    log = RUN / f"logs/calls-honcho-{history}.jsonl"
    logged = [json.loads(line) for line in log.open()] if log.exists() else []
    used = [c["usage"] for c in logged if c["usage"]]
    conclusions = request("POST", f"{base}/conclusions/list?size=1", {})
    (STORE / f"{history}.json").write_text(json.dumps(dict(
        tool="honcho", version="3.9.0", history=history, notes=len(docs), seconds=round(before + time.time() - began), llm_calls=len(logged),
        llm_input_tokens=sum(u["input_tokens"] for u in used), llm_output_tokens=sum(u["output_tokens"] for u in used), messages=len(todo),
        conclusions=conclusions.get("total"), failed=end[3], settings=dict(
            batch_tokens=int(BATCH_TOKENS), sessions=1, summaries=False, dream=DREAM, embedder=EMBEDDER, database="Postgres with pgvector", model="claude-haiku-5-5")), indent=1))


def main():
    command, history = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None
    if command == "start":
        start("api", "official", "tools")
    elif command == "stop":
        stop()
    elif command == "mcp":
        print(json.dumps({"type": "http", "url": f"http://localhost:{MCP_PORT}/{history}/mcp"}))
    elif Path(sys.prefix) != TOOL / "venv":
        os.execve(PYTHON, [str(PYTHON), *sys.argv], {**os.environ, **ENV})
    elif command == "load":
        load(history)
    else:
        dict(api=api, deriver=deriver, tools=tools)[command]()


main()
