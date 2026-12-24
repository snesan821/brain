"""Graphiti (the open part of Zep): graphiti-core, FalkorDB from the falkordblite wheel, and its own MCP server's read tools.

  graphiti.py load HISTORY | mcp HISTORY | start | stop
Notes go in with add_episode_bulk, in time order. The MCP service holds all histories; the address picks one.
"""
import asyncio
import collections
import contextvars
import fcntl
import json
import os
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != HERE] + [str(HERE.parent)]
RUN = Path(os.environ.get("NUMBER1_RUN", "number1-run")).resolve()
TOOL, STORE = RUN / "tools/graphiti", RUN / "stores/graphiti"
PYTHON = TOOL / "venv/bin/python"
DB_PORT, MCP_PORT = 18110, 18111
BATCH_CHARS = int(os.environ.get("GRAPHITI_BATCH_CHARS", 60000))  # notes per add_episode_bulk call
EPISODE_CHARS = int(os.environ.get("GRAPHITI_EPISODE_CHARS", 12000))  # short notes of one day share an episode up to this
EMBEDDER = "nomic-ai/nomic-embed-text-v1.5"  # the local embedder of Graphiti's README (there through Ollama)
THREADS = os.environ.get("ARM_THREADS", "1")
ENV = dict(HOME=str(TOOL / "home"), XDG_CACHE_HOME=str(TOOL / "home/.cache"), HF_HOME=str(TOOL / "hf"), FASTEMBED_CACHE_PATH=str(TOOL / "fastembed"),
           GRAPHITI_TELEMETRY_ENABLED="false", HF_HUB_DISABLE_TELEMETRY="1", CUDA_VISIBLE_DEVICES="", OMP_NUM_THREADS=THREADS,
           EMBEDDING_DIM="768", OPENAI_API_KEY="unused", BROWSER="0")


def listening(port):
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("localhost", port)) == 0


def spawn(name, command, port, seconds=120):
    """Start a service once, also when several loads ask at the same time."""
    STORE.mkdir(parents=True, exist_ok=True)
    with (STORE / "start.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if listening(port):
            return
        with (STORE / f"{name}.log").open("a") as log:
            process = subprocess.Popen(["nice", "-n", "15", *map(str, command)], stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                                       start_new_session=True, env={**os.environ, **ENV}, cwd=STORE, close_fds=True)
        with (STORE / "pids").open("a") as pids:
            print(process.pid, name, file=pids)
        for _ in range(seconds * 4):
            if listening(port):
                return
            if process.poll() is not None:
                break
            time.sleep(0.25)
    raise SystemExit(f"{name} did not start, see {STORE}/{name}.log")


def start_db():
    binaries = next((TOOL / "venv/lib").glob("python3*/site-packages/redislite/bin"))
    (STORE / "db").mkdir(parents=True, exist_ok=True)
    spawn("falkordb", [binaries / "redis-server", "--port", DB_PORT, "--bind", "localhost", "--dir", STORE / "db", "--save", "300 1",
                       "--loadmodule", binaries / "falkordb.so", "THREAD_COUNT", 2, "OMP_THREAD_COUNT", 1], DB_PORT)


def stop():
    file = STORE / "pids"
    for line in reversed(file.read_text().splitlines() if file.exists() else []):
        pid, name = line.split()
        with_args = Path(f"/proc/{pid}/cmdline")
        if with_args.exists() and (b"redis-server" in with_args.read_bytes() or b"graphiti.py" in with_args.read_bytes()):
            os.kill(int(pid), signal.SIGTERM)  # redis saves its data on SIGTERM
            for _ in range(240):
                if not with_args.exists() or not with_args.read_bytes():
                    break
                time.sleep(0.25)
    file.unlink(missing_ok=True)


def group(history):
    return history.replace("-", "_")  # a dash is an operator in FalkorDB's full-text queries


def clients(tag, calls=None):
    """Graphiti's three plug-in points: language model (claude_cli.ask), embedder (local), reranker (not used by its MCP tools)."""
    from fastembed import TextEmbedding
    from graphiti_core.cross_encoder.client import CrossEncoderClient
    from graphiti_core.embedder.client import EmbedderClient
    from graphiti_core.llm_client import LLMClient
    from graphiti_core.llm_client.config import LLMConfig

    import claude_cli
    prompt_name = contextvars.ContextVar("prompt_name", default="?")

    class Claude(LLMClient):
        async def generate_response(self, messages, *args, **kwargs):
            prompt_name.set(kwargs.get("prompt_name") or "?")
            return await super().generate_response(messages, *args, **kwargs)

        async def _generate_response(self, messages, response_model=None, max_tokens=0, model_size=None, *, model=None):
            if calls is not None:
                calls[prompt_name.get()] += 1
            system = "\n\n".join(m.content for m in messages if m.role == "system")
            user = "\n\n".join(m.content for m in messages if m.role != "system")
            schema = response_model.model_json_schema() if response_model else {"type": "object"}
            return await asyncio.to_thread(claude_cli.ask, system, user, tag=tag, schema=schema)

    class Local(EmbedderClient):
        def __init__(self):
            self.model, self.lock = TextEmbedding(EMBEDDER, threads=int(THREADS)), asyncio.Lock()

        async def create_batch(self, input_data_list):
            async with self.lock:
                return await asyncio.to_thread(lambda: [v.tolist() for v in self.model.embed([t or " " for t in input_data_list], batch_size=16)])

        async def create(self, input_data):
            return (await self.create_batch([input_data if isinstance(input_data, str) else " ".join(map(str, input_data))]))[0]

    class NoReranker(CrossEncoderClient):
        async def rank(self, query, passages):
            raise RuntimeError("the MCP tools rank with reciprocal rank fusion, a cross-encoder is never called")

    return Claude(LLMConfig(model=claude_cli.HAIKU)), Local(), NoReranker()


def episodes(docs):
    """One episode per note; short notes of the same day share one. Chats as 'speaker: text' messages, as the docs ask."""
    merged = []
    for doc in docs:
        body = "\n".join(f"{who}{f' ({at})' if at else ''}: {text}" for who, at, text in doc["turns"]) if doc["turns"] else doc["text"]
        last = merged[-1] if merged else None
        if last and last["date"] == doc["date"] and len(last["body"]) + len(body) < EPISODE_CHARS:
            last["body"] += f"\n\n[{doc['title']}]\n{body}"
            last["notes"] += 1
        else:
            merged.append(dict(name=doc["title"], date=doc["date"], body=body, chat=bool(doc["turns"]), notes=1))
    return merged


async def load(history):
    from graphiti_core import Graphiti
    from graphiti_core.driver.falkordb_driver import FalkorDriver
    from graphiti_core.llm_client import LLMRuntime, LLMTransport
    from graphiti_core.nodes import EpisodeType
    from graphiti_core.utils.bulk_utils import RawEpisode

    import claude_cli
    folder = STORE / history
    folder.mkdir(parents=True, exist_ok=True)
    (STORE / f"{history}.json").unlink(missing_ok=True)
    state_file = folder / "state.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else dict(done=0, uuids=[], seconds=0, prompts={})
    source = RUN / "corpora" / history
    docs = [json.loads(line) for line in (source / "docs.jsonl").open()]
    meta = json.loads((source / "meta.json").read_text())
    todo, batches, size = episodes(docs), [[]], 0
    for item in todo:
        if batches[-1] and size + len(item["body"]) > BATCH_CHARS:
            batches.append([])
            size = 0
        batches[-1].append(item)
        size += len(item["body"])
    start_db()
    calls = collections.Counter(state["prompts"])
    llm, embedder, reranker = clients(f"graphiti-{history}", calls)
    driver = FalkorDriver(host="localhost", port=DB_PORT, database=group(history))
    graph = Graphiti(graph_driver=driver, llm_runtime=LLMRuntime(model=LLMTransport(llm).model(claude_cli.HAIKU)), embedder=embedder,
                     cross_encoder=reranker)
    await graph.build_indices_and_constraints()
    # A batch that was cut off has saved its episodes but not its facts: take them out and do it again.
    await driver.execute_query("MATCH (e:Episodic) WHERE NOT e.uuid IN $done DETACH DELETE e", done=state["uuids"])
    for number, batch in enumerate(batches[state["done"]:], state["done"] + 1):
        start = time.time()
        raw = [RawEpisode(name=e["name"], content=e["body"], source=EpisodeType.message if e["chat"] else EpisodeType.text,
                          source_description=meta["about"], reference_time=datetime.fromisoformat(e["date"]).replace(tzinfo=timezone.utc))
               for e in batch]
        result = await graph.add_episode_bulk(raw, group_id=group(history))
        state["uuids"] += [e.uuid for e in result.episodes]
        state.update(done=number, seconds=state["seconds"] + time.time() - start, prompts=dict(calls))
        state_file.write_text(json.dumps(state))
        print(f"{history}: batch {number}/{len(batches)}, {len(batch)} episodes, {len(result.nodes)} entities, {len(result.edges)} facts, "
              f"{time.time() - start:.0f} s, model calls so far {sum(calls.values())}", flush=True)
    counts = {}
    for name, query in dict(entities="MATCH (n:Entity) RETURN count(n) AS n", facts="MATCH ()-[r:RELATES_TO]->() RETURN count(r) AS n",
                            invalidated="MATCH ()-[r:RELATES_TO]->() WHERE r.invalid_at IS NOT NULL RETURN count(r) AS n").items():
        counts[name] = (await driver.execute_query(query))[0][0]["n"]
    await driver.client.connection.bgsave(schedule=True)
    await graph.close()
    logged = [json.loads(line) for line in (RUN / f"logs/calls-graphiti-{history}.jsonl").open()]
    used = [c["usage"] for c in logged if c["usage"]]
    from importlib.metadata import version
    (STORE / f"{history}.json").write_text(json.dumps(dict(
        tool="graphiti", version=version("graphiti-core"), history=history, notes=len(docs), seconds=round(state["seconds"]), llm_calls=len(logged),
        llm_input_tokens=sum(u["input_tokens"] for u in used), llm_output_tokens=sum(u["output_tokens"] for u in used), chars=sum(len(d["text"]) for d in docs),
        episodes=len(todo), batches=len(batches), calls_by_prompt=dict(calls), **counts,
        settings=dict(loader="add_episode_bulk", batch_chars=BATCH_CHARS, episode_chars=EPISODE_CHARS, embedder=EMBEDDER, reranker="rrf (default)",
                      entity_types="none (core default)", database=f"FalkorDB (falkordblite {version('falkordblite')})", model=claude_cli.HAIKU)), indent=1))


def serve():
    """The official MCP server module with our clients; only its read tools, each tied to the history in the address."""
    sys.path.insert(0, str(TOOL / "src/mcp_server/src"))
    os.environ["CONFIG_PATH"] = str(TOOL / "src/mcp_server/config/config.yaml")
    import graphiti_mcp_server as official
    import uvicorn
    from mcp.server.mcpserver import Context, MCPServer

    llm, embedder, reranker = clients("graphiti-serve")
    official.LLMClientFactory.create = staticmethod(lambda config: llm)
    official.EmbedderFactory.create = staticmethod(lambda config: embedder)
    official.CrossEncoderFactory.create = staticmethod(lambda *configs: reranker)
    official.DatabaseDriverFactory.create_config = staticmethod(
        lambda config: dict(host="localhost", port=DB_PORT, username=None, password=None, database="default_db"))
    text = official.GRAPHITI_MCP_INSTRUCTIONS
    head, tools = text.split("Core tools:")
    head = "\n".join(p for p in head.split(" Pass reference_time to add_memory")[0:1]).replace(
        "Each piece of information is partitioned by group_id, so you can maintain separate\nknowledge domains in one graph.", "") + (
        " Facts carry valid_at / invalid_at metadata, so a fact can be superseded by newer\ninformation while its history is preserved.\n")
    keep = ("- search_nodes", "- search_memory_facts", "- get_episode_entities", "- get_entity_edge")
    items = ["- " + part.split("\n\n")[0].strip() for part in tools.split("\n- ")[1:]]
    server = MCPServer("Graphiti Agent Memory", instructions=head + "\nCore tools:\n" + "\n".join(i for i in items if i.startswith(keep)))

    def here(ctx):
        return group(ctx.request_context.request.scope["history"])

    def describe(function):
        return "\n".join(line for line in function.__doc__.splitlines() if not line.strip().startswith(("group_id:", "group_ids:")))

    async def search_nodes(ctx: Context, query: str, max_nodes: int = 10, entity_types: list[str] | None = None, center_node_uuid: str | None = None):
        return await official.search_nodes(query, here(ctx), max_nodes, entity_types, center_node_uuid)

    async def search_memory_facts(ctx: Context, query: str, max_facts: int = 10, center_node_uuid: str | None = None, edge_types: list[str] | None = None,
                                  valid_at_after: str | None = None, valid_at_before: str | None = None, invalid_at_after: str | None = None,
                                  invalid_at_before: str | None = None):
        return await official.search_memory_facts(query, here(ctx), max_facts, center_node_uuid, edge_types, valid_at_after, valid_at_before,
                                                  invalid_at_after, invalid_at_before)

    async def get_episodes(ctx: Context, max_episodes: int = 2):  # its default of 10 returns up to 100,000 characters here
        return await official.get_episodes(here(ctx), max_episodes)

    async def get_episode_entities(ctx: Context, episode_uuids: list[str]):
        return await official.get_episode_entities(episode_uuids, here(ctx))

    async def get_entity_edge(ctx: Context, uuid: str):
        return await official.get_entity_edge(uuid, here(ctx))

    for tool in (search_nodes, search_memory_facts, get_episodes, get_episode_entities, get_entity_edge):
        server.add_tool(tool, description=describe(getattr(official, tool.__name__)).replace("(default: 10)", "(default: 2)")
                        if tool is get_episodes else describe(getattr(official, tool.__name__)))
    inner = server.streamable_http_app(stateless_http=True, json_response=True, host="localhost")

    async def app(scope, receive, send):
        if scope["type"] == "http":
            _, history, *rest = scope["path"].split("/")
            path = "/" + "/".join(rest)
            scope = dict(scope, path=path, raw_path=path.encode(), history=history)
        await inner(scope, receive, send)

    async def main():
        official.config = official.GraphitiConfig()
        official.graphiti_service = official.GraphitiService(official.config, 10)
        await official.graphiti_service.initialize()
        await embedder.create("warm up")
        await uvicorn.Server(uvicorn.Config(app, host="localhost", port=MCP_PORT, log_level="warning")).serve()

    asyncio.run(main())


def main():
    command, history = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None
    if command == "start":
        start_db()
        spawn("mcp", [PYTHON, __file__, "serve"], MCP_PORT)
    elif command == "stop":
        stop()
    elif command == "mcp":
        print(json.dumps({"type": "http", "url": f"http://localhost:{MCP_PORT}/{history}/mcp"}))
    elif Path(sys.prefix) != TOOL / "venv":
        os.execve(PYTHON, [str(PYTHON), *sys.argv], {**os.environ, **ENV})
    elif command == "load":
        asyncio.run(load(history))
    elif command == "serve":
        serve()


main()
