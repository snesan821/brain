"""Cognee with its file databases (SQLite, LanceDB, Ladybug), its local embedder, and the recall tool of its own MCP server.

  cognee.py load HISTORY | mcp HISTORY | start [HISTORY ...] | stop
Every history has its own databases, and its own small service that is started when `mcp` is first asked for it.
Loading is add() of the note files and cognify(); Claude Haiku extracts the graph, several chunks in one call.
"""
import asyncio
import fcntl
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != HERE] + [str(HERE.parent)]
RUN = Path(os.environ.get("NUMBER1_RUN", "number1-run")).resolve()
TOOL, STORE = RUN / "tools/cognee", RUN / "stores/cognee"
PYTHON = TOOL / "venv/bin/python"
FIRST_PORT = 18130
CALL_CHARS = int(os.environ.get("COGNEE_CALL_CHARS", 15000))  # chunk texts in one model call (20,000 came close to the output limit); Cognee itself sends one chunk per call
ANSWERS = os.environ.get("COGNEE_ANSWERS", "0") == "1"  # let a language model write answers at question time (Cognee's default)
TOP_K = int(os.environ.get("COGNEE_TOP_K", 5))
# Cognee's local default until 1.6. Its present one, perplexity-ai/pplx-embed-v1-0.6b, was not done with 160,000 characters after 6 minutes on 3 cores here.
EMBEDDER = os.environ.get("COGNEE_EMBEDDER", "BAAI/bge-small-en-v1.5")
THREADS = os.environ.get("ARM_THREADS", "1")


HINTS = "TEMPORAL_NORMALIZATION_HINTS:"


def environment(history):
    folder = STORE / history
    return dict(HOME=str(TOOL / "home"), XDG_CACHE_HOME=str(TOOL / "home/.cache"), HF_HOME=str(TOOL / "hf"), FASTEMBED_CACHE_PATH=str(TOOL / "fastembed"),
                SYSTEM_ROOT_DIRECTORY=str(folder / "system"), DATA_ROOT_DIRECTORY=str(folder / "data"), CACHE_ROOT_DIRECTORY=str(folder / "cache"),
                COGNEE_LOGS_DIR=str(folder / "logs"), LOG_LEVEL="WARNING", TELEMETRY_DISABLED="1", DO_NOT_TRACK="1", HF_HUB_DISABLE_TELEMETRY="1",
                LITELLM_LOCAL_MODEL_COST_MAP="True", COGNEE_SKIP_CONNECTION_TEST="true", ENABLE_BACKEND_ACCESS_CONTROL="false", CACHING="false",
                LLM_API_KEY="unused", LLM_PROVIDER="anthropic", LLM_MODEL="anthropic/claude-haiku-5-5", GRAPH_EXTRACTOR="llm", LLM_RATE_LIMIT_ENABLED="false",
                EMBEDDING_PROVIDER="fastembed", EMBEDDING_MODEL=EMBEDDER, EMBEDDING_MAX_COMPLETION_TOKENS="512", EMBEDDING_BATCH_SIZE="8",
                CUDA_VISIBLE_DEVICES="", OMP_NUM_THREADS=THREADS, TOKENIZERS_PARALLELISM="false", RAYON_NUM_THREADS=THREADS, LANCE_CPU_THREADS=THREADS)


def port(history):
    return FIRST_PORT + sorted(p.name for p in (RUN / "corpora").iterdir()).index(history)


def listening(number):
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("localhost", number)) == 0


def start(history):
    STORE.mkdir(parents=True, exist_ok=True)
    with (STORE / f"{history}.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if listening(port(history)):
            return
        with (STORE / history / "serve.log").open("a") as log:
            process = subprocess.Popen(["nice", "-n", "15", str(PYTHON), __file__, "serve", history], stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                                       start_new_session=True, env={**os.environ, **environment(history)}, cwd=STORE / history)
        with (STORE / "pids").open("a") as pids:
            print(process.pid, history, file=pids)
        for _ in range(1200):
            if listening(port(history)):
                return
            if process.poll() is not None:
                break
            time.sleep(0.25)
        raise SystemExit(f"no service for {history}, see {STORE}/{history}/serve.log")


def stop():
    file = STORE / "pids"
    for line in file.read_text().splitlines() if file.exists() else []:
        command = Path(f"/proc/{line.split()[0]}/cmdline")
        if command.exists() and b"cognee.py" in command.read_bytes():
            os.kill(int(line.split()[0]), signal.SIGTERM)
    file.unlink(missing_ok=True)


def plug_in(tag):
    """Claude Haiku behind Cognee's one entry point for model calls. Chunks waiting at the same time share a call."""
    from fastembed import TextEmbedding

    import claude_cli
    from cognee.infrastructure.llm.LLMGateway import LLMGateway

    build = TextEmbedding.__init__  # Cognee has no setting for the threads of its embedder

    def init(self, *args, **kwargs):
        build(self, *args, **{**kwargs, "threads": int(THREADS)})
    TextEmbedding.__init__ = init

    waiting, counts = {}, dict(chunks=0, calls=0)

    async def one(text, system, model):
        counts["calls"] += 1
        if model is str:
            return await asyncio.to_thread(claude_cli.ask, system, text, tag=tag)
        return model.model_validate(await asyncio.to_thread(claude_cli.ask, system, text, tag=tag, schema=model.model_json_schema()))

    async def several(batch, system, model):
        if len(batch) == 1:
            replies = {}
        else:
            counts["calls"] += 1
            inner = model.model_json_schema()
            schema = {"type": "object", "required": ["results"], "$defs": inner.pop("$defs", {}), "properties": {"results": {"type": "array", "items": {
                "type": "object", "required": ["index", "result"], "properties": {"index": {"type": "integer"}, "result": inner}}}}}
            prompt = "\n\n".join(f'<text index="{i}">\n{text}\n</text>' + (f'\n<hints for="{i}">\n{HINTS}{hints}\n</hints>' if hints else "")
                                 for i, (text, hints, _) in enumerate(batch))
            rule = (f"\n\nThe input holds {len(batch)} separate texts. Follow the instructions above for each text on its own, as fully as if it were the "
                    "only one, and return one result per text, with its index.")
            try:
                reply = await asyncio.to_thread(claude_cli.ask, system + rule, prompt, tag=tag, schema=schema)
                replies = {r["index"]: r["result"] for r in reply["results"]}
            except RuntimeError as error:
                print("a shared call failed, its chunks go one by one:", error, file=sys.stderr)
                replies = {}
        for i, (text, hints, future) in enumerate(batch):
            try:
                result = model.model_validate(replies[i]) if i in replies else await one(text, system + HINTS * bool(hints) + hints, model)
            except Exception as error:
                if not future.done():
                    future.set_exception(error)
                continue
            if not future.done():
                future.set_result(result)

    async def flush(key, delay):
        await asyncio.sleep(delay)
        batch = waiting.pop(key, None)
        if batch:
            await several(batch["items"], key[0], key[1])

    async def ask(text_input, system_prompt, response_model, **_):
        if response_model is str or "nodes" not in getattr(response_model, "model_fields", {}):
            return await one(text_input, system_prompt, response_model)
        counts["chunks"] += 1
        system, _, hints = system_prompt.partition(HINTS)  # resolved dates of this chunk, at the end of the system prompt
        key, future = (system, response_model), asyncio.get_running_loop().create_future()
        batch = waiting.setdefault(key, dict(items=[], chars=0, timer=None))
        batch["items"].append((text_input, hints, future))
        batch["chars"] += len(text_input)
        if batch["timer"]:
            batch["timer"].cancel()
        full = batch["chars"] >= CALL_CHARS
        if full:
            waiting.pop(key)
            batch["timer"] = asyncio.create_task(several(batch["items"], *key))
        else:
            batch["timer"] = asyncio.create_task(flush(key, 5))
        return await future

    LLMGateway.acreate_structured_output = staticmethod(ask)
    return counts


async def load(history):
    began = time.time()
    tag = f"cognee-{history}"
    (STORE / f"{history}.json").unlink(missing_ok=True)
    counts = plug_in(tag)
    import cognee

    source = RUN / "corpora" / history
    docs = [json.loads(line) for line in (source / "docs.jsonl").open()]
    files = [str(source / "plain" / doc["path"]) for doc in docs]
    await cognee.add(files, dataset_name="history")
    print(f"{history}: {len(files)} notes added, {time.time() - began:.0f} s", flush=True)
    await cognee.cognify(datasets=["history"])  # skips notes that an earlier, interrupted run has finished
    from cognee.infrastructure.databases.graph import get_graph_engine
    nodes, edges = await (await get_graph_engine()).get_graph_data()
    log = RUN / f"logs/calls-{tag}.jsonl"
    logged = [json.loads(line) for line in log.open()] if log.exists() else []
    used = [c["usage"] for c in logged if c["usage"]]
    from importlib.metadata import version
    (STORE / f"{history}.json").write_text(json.dumps(dict(
        tool="cognee", version=version("cognee"), history=history, notes=len(docs), seconds=round(time.time() - began), llm_calls=len(logged),
        llm_input_tokens=sum(u["input_tokens"] for u in used), llm_output_tokens=sum(u["output_tokens"] for u in used), nodes=len(nodes), edges=len(edges),
        chunks_this_run=counts["chunks"], settings=dict(chunk_tokens=512, call_chars=CALL_CHARS, embedder=EMBEDDER, databases="SQLite, LanceDB, Ladybug",
                                                       summaries="from_extraction (default)", model="claude-haiku-5-5")), indent=1))
    print((STORE / f"{history}.json").read_text(), flush=True)


def serve(history):
    plug_in("cognee-serve")
    sys.path.insert(0, str(TOOL / "src/cognee-mcp"))
    import uvicorn
    from mcp.server.mcpserver import MCPServer

    import src.server as official
    official.cognee_client = official.CogneeClient()
    kinds = {"HYBRID_COMPLETION": "document passages with the neighbourhoods of matching entities (the default)",
             "GRAPH_COMPLETION": "triplet search over the knowledge graph, for relationship-heavy questions",
             "CHUNKS": "vector similarity over document chunks", "CHUNKS_LEXICAL": "BM25 keyword search over chunks, for exact terms and phrases",
             "SUMMARIES": "vector search over stored text summaries"}

    async def recall(query: str, search_type: str = "HYBRID_COMPLETION", top_k: int = TOP_K) -> str:
        if search_type not in kinds:
            return "Unknown search_type. Use one of: " + ", ".join(kinds)
        completion = search_type.endswith("COMPLETION")
        lanes = dict(chunks_top_k=top_k, entities_top_k=top_k, facts_top_k=top_k) if search_type == "HYBRID_COMPLETION" else None
        blocks = await official.recall(query, search_type=search_type, top_k=top_k, only_context=completion and not ANSWERS, retriever_specific_config=lanes)
        return "\n".join(b.text for b in blocks)

    server = MCPServer("cognee")
    server.add_tool(recall, description=(
        "Search memory.\n\nquery: Natural language query to search for.\nsearch_type: " + "; ".join(f"{k}: {v}" for k, v in kinds.items()) + "."
        + ("" if ANSWERS else " Every type returns the retrieved context.") + f"\ntop_k: Maximum results to return (default: {TOP_K})."))
    app = server.streamable_http_app(stateless_http=True, json_response=True, host="localhost")

    async def main():
        await recall("warm up")
        await uvicorn.Server(uvicorn.Config(app, host="localhost", port=port(history), log_level="warning")).serve()
    asyncio.run(main())


def main():
    command, history = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None
    if command == "start":
        for name in sys.argv[2:]:
            start(name)
    elif command == "stop":
        stop()
    elif command == "mcp":
        start(history)
        print(json.dumps({"type": "http", "url": f"http://localhost:{port(history)}/mcp"}))
    elif Path(sys.prefix) != TOOL / "venv":
        os.execve(PYTHON, [str(PYTHON), *sys.argv], {**os.environ, **environment(history)})
    elif command == "load":
        asyncio.run(load(history))
    elif command == "serve":
        serve(history)


main()
