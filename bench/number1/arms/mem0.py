"""Mem0 open source (mem0ai 2.2.1): load HISTORY | calls HISTORY | mcp HISTORY | start | stop.

Loading follows Mem0's own benchmark code: Memory.add(messages, user_id) in time order, facts extracted by the language
model, every fact dated with the day of its conversation. Search is Mem0's default hybrid: vectors + BM25 + entities.
One local service answers MCP for all loaded histories, as an on-disk Qdrant store can be open in one process only.
"""
import fcntl
import functools
import itertools
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

RUN = Path(os.environ.get("NUMBER1_RUN", "number1-run")).resolve()
CODE = Path(__file__).resolve().parent.parent
HOME = RUN / "tools/mem0"
STORES = RUN / "stores/mem0"
PYTHON = HOME / "venv/bin/python"
PORT = 18170
USER = "user"
EMBEDDER, DIMENSIONS = "thenlper/gte-large", 1024  # the default of Mem0's Python FastEmbed provider
MAX_CHARS = 20000  # per add() call, and so per model call; a call never holds more than one day
THREADS = os.environ.get("MEM0_THREADS", "1")
ENV = dict(MEM0_TELEMETRY="False", HF_HUB_DISABLE_TELEMETRY="1", HF_HUB_OFFLINE="1", DO_NOT_TRACK="1", CUDA_VISIBLE_DEVICES="",
           OMP_NUM_THREADS=THREADS, HOME=str(HOME / "home"), MEM0_DIR=str(HOME / "home/.mem0"), XDG_CACHE_HOME=str(HOME / "cache"),
           HF_HOME=str(HOME / "hf"), FASTEMBED_CACHE_PATH=str(HOME / "fastembed"), TMPDIR=str(RUN / "tmp"))


class ClaudeLLM:
    """The language model of Mem0: one headless Claude Haiku call per extraction."""
    tag = "mem0"

    def __init__(self, config=None):
        self.config = config

    def generate_response(self, messages, response_format=None, tools=None, tool_choice="auto", **_):
        from claude_cli import ask
        from mem0.memory.utils import extract_json, remove_code_blocks
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        prompt = "\n\n".join(m["content"] for m in messages if m["role"] != "system")
        for _ in range(3):  # Mem0 silently stores nothing when the reply is not JSON, so check it here
            reply = remove_code_blocks(ask(system, prompt, tag=self.tag))
            for text in (reply, extract_json(reply)):
                try:
                    if isinstance(json.loads(text, strict=False)["memory"], list):
                        return text
                except (ValueError, KeyError, TypeError):
                    pass
        raise RuntimeError("no valid JSON from the model: " + reply[:300])


def memory(folder, embedder=None):
    """Mem0 with its default store (Qdrant on disk) and FastEmbed; `embedder` shares one loaded model between stores."""
    import mem0.embeddings.fastembed as fastembed
    from mem0 import Memory
    from mem0.utils.factory import EmbedderFactory, LlmFactory
    LlmFactory.register_provider("litellm", f"{__name__}.ClaudeLLM")  # the config check accepts only names it knows
    if embedder:
        EmbedderFactory.create = lambda *_: embedder
    else:
        fastembed.TextEmbedding = functools.partial(fastembed.TextEmbedding, threads=int(THREADS))
    made = Memory.from_config({
        "llm": {"provider": "litellm", "config": {}},
        "embedder": {"provider": "fastembed", "config": {"model": EMBEDDER, "embedding_dims": DIMENSIONS}},
        "vector_store": {"provider": "qdrant", "config": {"path": str(folder / "qdrant"), "on_disk": True, "embedding_model_dims": DIMENSIONS}},
        "history_db_path": str(folder / "history.db")})
    if not embedder:  # Mem0 embeds lists one by one; the same vectors come out of FastEmbed's own batches in half the time
        made.embedding_model.embed_batch = lambda texts, memory_action="add": [
            vector.tolist() for vector in made.embedding_model.dense_model.embed([text.replace("\n", " ") for text in texts], batch_size=16)]
    return made


def messages_of(doc, kind):
    """One note as Mem0 messages; speakers of group chats go in front of the text, as in Mem0's LoCoMo run."""
    if not doc["turns"]:
        pieces, text = [], doc["text"]
        while text:
            cut = len(text) if len(text) <= MAX_CHARS else text.rfind("\n", 1, MAX_CHARS) + 1 or MAX_CHARS
            pieces.append(text[:cut])
            text = text[cut:]
        return [{"role": "user", "content": piece} for piece in pieces]
    if kind == "assistant_chat":
        return [{"role": speaker if speaker in ("user", "assistant") else "user", "content": text} for speaker, _, text in doc["turns"]]
    return [{"role": "user", "content": f"[{when}] {speaker}: {text}" if when else f"{speaker}: {text}"} for speaker, when, text in doc["turns"]]


def batches(history, kind):
    """(day, messages) in time order: notes of one day together, up to MAX_CHARS."""
    docs = map(json.loads, (RUN / f"corpora/{history}/docs.jsonl").open())
    for day, group in itertools.groupby(docs, key=lambda doc: doc["date"]):
        batch, size = [], 0
        for doc in group:
            note = messages_of(doc, kind)
            length = sum(len(m["content"]) for m in note)
            if batch and size + length > MAX_CHARS:
                yield day, batch
                batch, size = [], 0
            for message in note:
                if batch and size + len(message["content"]) > MAX_CHARS:
                    yield day, batch
                    batch, size = [], 0
                batch.append(message)
                size += len(message["content"])
        if batch:
            yield day, batch


def load(history):
    import mem0
    import mem0.memory.main as main
    from qdrant_client import models
    folder, done_file = STORES / history, STORES / f"{history}.json"
    folder.mkdir(parents=True, exist_ok=True)
    lock = (folder / "lock").open("w")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if done_file.exists():
        return print(done_file.read_text())
    ClaudeLLM.tag = f"mem0-{history}"
    kind = json.loads((RUN / f"corpora/{history}/meta.json").read_text())["kind"]
    todo = list(batches(history, kind))
    state_file = folder / "state.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else dict(done=0, seconds=0, memories=0)
    store = memory(folder)
    build_prompt = main.generate_additive_extraction_prompt
    # A batch that was cut off half-way is taken out before it is loaded again.
    store.vector_store.client.delete(store.collection_name, models.FilterSelector(filter=models.Filter(
        must=[models.FieldCondition(key="batch", match=models.MatchValue(value=state["done"]))])))
    for number in range(state["done"], len(todo)):
        start = time.perf_counter()
        day, messages = todo[number]
        # The open source add() takes no timestamp, so it would call every conversation today's. Mem0's own prompt builder
        # has the parameter, and "created_at" in the metadata is kept as given.
        main.generate_additive_extraction_prompt = functools.partial(build_prompt, timestamp=day, current_date=day)
        added = store.add(messages, user_id=USER, metadata={"created_at": day, "batch": number})["results"]
        state = dict(done=number + 1, seconds=state["seconds"] + time.perf_counter() - start, memories=state["memories"] + len(added))
        state_file.write_text(json.dumps(state))
        print(f"{history} {number + 1}/{len(todo)} {day} +{len(added)} memories, {time.perf_counter() - start:.0f} s", flush=True)
    store.close()
    store.vector_store.client.close()
    log = RUN / f"logs/calls-mem0-{history}.jsonl"
    calls = [json.loads(line) for line in log.open()] if log.exists() else []
    used = [call["usage"] for call in calls if call["usage"]]
    done_file.write_text(json.dumps(dict(
        tool="mem0", version=mem0.__version__, history=history, notes=sum(1 for _ in (RUN / f"corpora/{history}/docs.jsonl").open()),
        seconds=round(state["seconds"], 1), llm_calls=len(calls), llm_input_tokens=sum(u["input_tokens"] for u in used),
        llm_cached_input_tokens=sum(u["cached_input_tokens"] for u in used), llm_output_tokens=sum(u["output_tokens"] for u in used),
        adds=len(todo), memories=state["memories"], settings=dict(
            infer=True, embedder="fastembed " + EMBEDDER, vector_store="qdrant on disk", keyword="Qdrant/bm25", entities="spaCy en_core_web_sm",
            rerank=False, top_k=20, threshold=0.1, max_chars_per_add=MAX_CHARS, one_day_per_add=True)), indent=1))
    print(done_file.read_text())


def serve():
    from typing import Annotated, Any

    from mcp.server.mcpserver import Context, MCPServer
    from pydantic import Field
    stores, opening = {}, threading.Lock()
    model = memory(HOME / "warm").embedding_model
    model.embed("warm up")
    server = MCPServer("mem0")
    Filters = Annotated[dict[str, Any] | None, Field(description="Additional filter clauses (user_id injected automatically).")]

    def call(context, method, *args, **options):
        """Run on the history named in the URL, one call at a time per history: Qdrant's local mode is not thread-safe."""
        history = context.request_context.request.query_params["history"]
        with opening:
            if history not in stores:
                if not (STORES / f"{history}.json").exists():
                    raise ValueError("this history is not loaded")
                stores[history] = memory(STORES / history, model), threading.Lock()
        store, alone = stores[history]
        with alone:
            return getattr(store, method)(*args, **options)

    def scoped(filters):
        return {"user_id": USER, **{k: v for k, v in (filters or {}).items() if k != "user_id"}}

    def text(items):
        fields = ("id", "memory", "created_at", "attributed_to", "score")
        return json.dumps({"results": [{k: round(m[k], 3) if k == "score" else m[k] for k in fields if m.get(k) is not None} for m in items]},
                          ensure_ascii=False)

    # Names, descriptions and parameters as in Mem0's own MCP server (github.com/mem0ai/mem0-mcp), less what only its cloud has.
    @server.tool(description="""Run a semantic search over existing memories.

        Use filters to narrow results. Common filter patterns:
        - Recent memories: {"AND": [{"created_at": {"gte": "2024-01-01"}}]}

        user_id is automatically added to filters if not provided.
        """)
    def search_memories(context: Context, query: Annotated[str, Field(description="Natural language description of what to find.")],
                        filters: Filters = None,
                        limit: Annotated[int | None, Field(description="Maximum number of results to return (default 20).")] = None) -> str:
        return text(call(context, "search", query, filters=scoped(filters), **({"top_k": limit} if limit else {}))["results"])

    @server.tool(description="""Page through memories using filters instead of search.

        Use filters to list specific memories. Common filter patterns:
        - Recent memories: {"AND": [{"created_at": {"gte": "2024-01-01"}}]}

        Pagination: Use page (1-indexed) and page_size for browsing results.
        user_id is automatically added to filters if not provided.
        """)
    def get_memories(context: Context, filters: Filters = None,
                     page: Annotated[int | None, Field(description="1-indexed page number when paginating.")] = None,
                     page_size: Annotated[int | None, Field(description="Number of memories per page (default 10).")] = None) -> str:
        size, first = page_size or 10, ((page or 1) - 1) * (page_size or 10)
        return text(call(context, "get_all", filters=scoped(filters), top_k=first + size)["results"][first:])

    @server.tool(description="Fetch a single memory once you know its memory_id.")
    def get_memory(context: Context, memory_id: Annotated[str, Field(description="Exact memory_id to fetch.")]) -> str:
        found = call(context, "get", memory_id)
        return text([found] if found else [])

    server.run("streamable-http", host="localhost", port=PORT, stateless_http=True, json_response=True)


def listening():
    with socket.socket() as probe:
        return probe.connect_ex(("localhost", PORT)) == 0


def start():
    if listening():
        return print("already running")
    STORES.mkdir(parents=True, exist_ok=True)
    with (STORES / "service.log").open("a") as log:
        service = subprocess.Popen([PYTHON, __file__, "serve"], stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    (STORES / "pids").write_text(f"{service.pid}\n")
    while not listening():
        if service.poll() is not None:
            sys.exit(f"the service stopped, see {STORES}/service.log")
        time.sleep(0.5)
    print("running, pid", service.pid)


def stop():
    pids = STORES / "pids"
    for pid in pids.read_text().split() if pids.exists() else []:
        command = Path(f"/proc/{pid}/cmdline")
        if command.exists() and b"arms/mem0.py" in command.read_bytes():
            os.kill(int(pid), signal.SIGTERM)
    pids.unlink(missing_ok=True)


if __name__ == "__main__":
    command, *names = sys.argv[1:]
    if command == "mcp":
        print(json.dumps({"type": "http", "url": f"http://localhost:{PORT}/mcp?history={names[0]}"}))
    elif command == "calls":  # how many model calls a load takes, without making them
        print(sum(1 for _ in batches(names[0], json.loads((RUN / f"corpora/{names[0]}/meta.json").read_text())["kind"])))
    elif command in ("start", "stop"):
        globals()[command]()
    elif Path(sys.prefix) != HOME / "venv" or os.environ.get("MEM0_TELEMETRY") != "False":
        os.execve(PYTHON, [str(PYTHON), str(Path(__file__).resolve()), command, *names], {**os.environ, **ENV})
    else:
        sys.path[0] = str(CODE)  # for claude_cli; and this file must not hide the package of the same name
        {"load": load, "serve": serve}[command](*names)
