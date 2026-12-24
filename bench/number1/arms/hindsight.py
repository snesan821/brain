"""Hindsight (Vectorize) 1.4.1 as one arm of the test.

    hindsight.py start | stop | load HISTORY | mcp HISTORY

One API server for all histories, one memory bank per history, with its own embedded Postgres, embedding model and
reranker. The same file is also the server's language model: Hindsight takes "module:Class" as a provider, and ClaudeCli
below passes every call to claude_cli.ask, so tokens land in logs/calls-hindsight-HISTORY.jsonl (fact extraction) and
logs/calls-hindsight-HISTORY-observations.jsonl (consolidation).
"""
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

RUN = Path(os.environ.get("NUMBER1_RUN", "number1-run")).resolve()
CODE = Path(__file__).resolve().parents[1]
TOOL, STORES = RUN / "tools/hindsight", RUN / "stores/hindsight"
VERSION, PORT, PG_PORT = "1.4.1", 18140, 18141
URL = f"http://localhost:{PORT}"
SETTINGS = {
    "HINDSIGHT_API_LLM_PROVIDER": "hindsight_arm:ClaudeCli",
    "HINDSIGHT_API_LLM_MODEL": "claude-haiku-5-5",
    "HINDSIGHT_API_LLM_REASONING_EFFORT": "medium",
    "HINDSIGHT_API_LLM_MAX_CONCURRENT": os.environ.get("HINDSIGHT_CALLS", "4"),
    "HINDSIGHT_API_RETAIN_CHUNK_SIZE": os.environ.get("HINDSIGHT_CHUNK", "3000"),
    "HINDSIGHT_API_CONSOLIDATION_LLM_BATCH_SIZE": os.environ.get("HINDSIGHT_FACTS", "8"),
    "HINDSIGHT_API_FAIL_ON_EXTRACTION_ERRORS": "true",
    "HINDSIGHT_API_MCP_ENABLED_TOOLS": "recall",
    "HINDSIGHT_API_MCP_EXTENSION": "hindsight_arm:RecallSize",
    "HINDSIGHT_API_EMBEDDINGS_LOCAL_MAX_CONCURRENT": "1",
    # The docs' advice for a machine without a GPU (developer/performance, "Reranker on CPU"); the defaults are off, 4, 300.
    "HINDSIGHT_API_RERANKER_LOCAL_BUCKET_BATCHING": "true",
    "HINDSIGHT_API_RERANKER_LOCAL_MAX_CONCURRENT": os.environ.get("HINDSIGHT_RERANKS", "1"),
    "HINDSIGHT_API_RERANKER_MAX_CANDIDATES": os.environ.get("HINDSIGHT_CANDIDATES", "100"),
    # "RRF only (no model)" in developer/models. On this processor the default reranker took minutes a recall and FlashRank, the docs'
    # advice for a CPU, 12 to 45 s. In the pilot RRF passed as many tasks as FlashRank in a third of the time.
    "HINDSIGHT_API_RERANKER_PROVIDER": os.environ.get("HINDSIGHT_RERANKER", "rrf"),
    "HINDSIGHT_API_RERANKER_FLASHRANK_CACHE_DIR": str(TOOL / "flashrank"),
    # On a crowded machine recalls may queue: never refuse one (503 after 30 s) or skip its reranking (after 300 s).
    "HINDSIGHT_API_ADMISSION_RECALL_MAX_IN_FLIGHT": "-1",
    "HINDSIGHT_API_RERANKER_LOCAL_TIMEOUT": "0",
}
CORES = os.environ.get("HINDSIGHT_CORES", "0-15")  # the server, its Postgres and its claude calls stay on these CPU threads
MAX_TOKENS = int(os.environ.get("HINDSIGHT_MAX_TOKENS", "3000"))  # default of recall's max_tokens (fact text only); Hindsight's own is 4096, over the size rule of the test
BATCH = 24  # notes per retain request


# ---- inside the server ----------------------------------------------------------------------------------------------
if "hindsight_api" in sys.modules:
    import asyncio
    from concurrent.futures import ThreadPoolExecutor

    from claude_cli import ask
    from hindsight_api.engine.llm_interface import LLMInterface
    from hindsight_api.engine.providers.openai_compatible_llm import parse_json_reply
    from hindsight_api.engine.response_models import LLMCallResult, TokenUsage
    from hindsight_api.engine.structured_output import provider_json_schema
    from hindsight_api.extensions import MCPExtension
    from hindsight_api.schema_context import get_current_bank_id

    THREADS = ThreadPoolExecutor(64)

    class ClaudeCli(LLMInterface):
        """Hindsight's own claude-code provider with claude_cli.ask in place of the Agent SDK: same prompt layout."""

        async def verify_connection(self):
            pass

        async def cleanup(self):
            pass

        async def call(self, messages, response_format=None, scope="memory", skip_validation=False, **_):
            system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
            prompt = "\n\n".join(m["content"] if m["role"] == "user" else f"[Previous assistant response: {m['content']}]"
                                 for m in messages if m["role"] != "system")
            if response_format is not None and hasattr(response_format, "model_json_schema"):
                schema = json.dumps(provider_json_schema(response_format), separators=(",", ":"), ensure_ascii=False)
                prompt += (f"\n\nYou must respond with valid JSON matching this schema:\n{schema}\n\n"
                           "Respond with ONLY the JSON, no markdown formatting.")
            tag = f"hindsight-{get_current_bank_id() or 'unknown'}" + ("-observations" if "consolidation" in scope else "")
            for attempt in range(3):
                text = await asyncio.get_running_loop().run_in_executor(
                    THREADS, lambda: ask(system, prompt, model=self.model, effort=self.reasoning_effort or "medium", tag=tag))
                try:
                    value = text if response_format is None else parse_json_reply(text, response_format,
                                                                                  skip_validation=skip_validation)
                    break
                except json.JSONDecodeError:
                    if attempt == 2:
                        raise
            used = TokenUsage(input_tokens=len(system + prompt) // 4, output_tokens=len(text) // 4,
                              total_tokens=len(system + prompt + text) // 4)  # an estimate; the log has the real counts
            return LLMCallResult(content=value, usage=used)

    class RecallSize(MCPExtension):
        """The official recall tool, unchanged but for the default of max_tokens."""

        def register_tools(self, mcp, memory):
            from fastmcp.tools import Tool
            from fastmcp.tools.tool_transform import ArgTransform
            from hindsight_api.api.mcp import _get_mcp_tools

            recall = _get_mcp_tools(mcp).get("recall")
            if recall:  # the knowledge-bank endpoint has none
                mcp.add_tool(Tool.from_tool(recall, transform_args={"max_tokens": ArgTransform(default=MAX_TOKENS)}))


# ---- the commands ---------------------------------------------------------------------------------------------------
def api(method, path, body=None, timeout=60):
    request = urllib.request.Request(URL + path, None if body is None else json.dumps(body).encode(),
                                     {"Content-Type": "application/json"}, method=method)
    with urllib.request.urlopen(request, timeout=timeout) as reply:
        return json.load(reply)


def healthy():
    try:
        return api("GET", "/health", timeout=5).get("status") == "healthy"
    except (OSError, ValueError):
        return False


def start():
    if healthy():
        return
    ext = TOOL / "ext"
    for folder in (ext, STORES, TOOL / "tmp"):
        folder.mkdir(parents=True, exist_ok=True)
    for name, target in {"hindsight_arm.py": Path(__file__).resolve(), "claude_cli.py": CODE / "claude_cli.py"}.items():
        (ext / name).unlink(missing_ok=True)
        (ext / name).symlink_to(target)
    threads = os.environ.get("HINDSIGHT_THREADS", "2")
    env = dict(os.environ, **SETTINGS, HOME=str(TOOL / "home"), HF_HOME=str(TOOL / "hf"), HF_HUB_OFFLINE="1",
               HF_HUB_DISABLE_TELEMETRY="1", DO_NOT_TRACK="1", PYTHONPATH=str(ext), CUDA_VISIBLE_DEVICES="",
               OMP_NUM_THREADS=threads, MKL_NUM_THREADS=threads, OPENBLAS_NUM_THREADS=threads,
               RAYON_NUM_THREADS=threads, TOKENIZERS_PARALLELISM="false", TMPDIR=str(TOOL / "tmp"),
               HINDSIGHT_API_DATABASE_URL=f"pg0://hindsight:{PG_PORT}?data_dir={STORES}/postgres")
    with (STORES / "server.log").open("a") as log:
        server = subprocess.Popen(["taskset", "-c", CORES, "nice", "-n", "15", str(TOOL / "venv/bin/hindsight-api"), "--host", "localhost", "--port",
                                   str(PORT)], cwd=ext, env=env, stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                                  start_new_session=True)
    (STORES / "pids").write_text(f"{server.pid}\n")
    for _ in range(900):
        if healthy():
            postmaster = STORES / "postgres/postmaster.pid"
            if postmaster.exists():
                (STORES / "pids").write_text(f"{server.pid}\n{postmaster.read_text().split()[0]}\n")
            return
        if server.poll() is not None:
            break
        time.sleep(1)
    sys.exit(f"Hindsight did not start, see {STORES}/server.log")


def stop():
    """The server first, then its Postgres; only the recorded pids."""
    file = STORES / "pids"
    for pid in map(int, file.read_text().split()) if file.exists() else ():
        try:
            if b"hindsight" not in Path(f"/proc/{pid}/cmdline").read_bytes():
                continue
            os.kill(pid, signal.SIGINT)
            for _ in range(240):  # it lets running tasks finish for a while
                os.kill(pid, 0)
                time.sleep(0.5)
            sys.exit(f"process {pid} is still running")
        except (ProcessLookupError, FileNotFoundError):
            pass
    file.unlink(missing_ok=True)


def item(note, kind, about):
    """One note as one document, in the form the retain docs give: "Name (time): text" lines, a context, the date."""
    if note["turns"]:
        lines = []
        for speaker, clock, text in note["turns"]:
            phase, clock = clock[:-5].strip(" ()"), clock[-5:]
            said = f"{speaker} ({note['date']} {clock})" if clock else speaker
            lines.append(f"{said}: [{phase}] {text}" if phase else f"{said}: {text}")
        content = "\n".join(lines)
    else:
        content = note["text"]
    context = "conversation between the user and their AI assistant" if kind == "assistant_chat" else f"{about} {note['title']}"
    return dict(content=content, timestamp=f"{note['date']}T00:00:00Z", context=context, document_id=note["path"])


def spent(tag):
    file = RUN / f"logs/calls-{tag}.jsonl"
    rows = [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []
    used = [r["usage"] for r in rows if r["usage"]]
    return dict(calls=len(rows), input_tokens=sum(u["input_tokens"] for u in used), output_tokens=sum(u["output_tokens"] for u in used))


def load(history, bank=None):
    """Load, or go on with, one history; the time of runs that were stopped with Ctrl-C counts too."""
    begun, bank = time.time(), bank or history
    (STORES / bank).mkdir(parents=True, exist_ok=True)
    try:
        fill(history, bank, begun)
    finally:
        with (STORES / bank / "runs.jsonl").open("a") as runs:
            print(json.dumps(dict(at=begun, seconds=round(time.time() - begun), load_average=os.getloadavg())), file=runs)


def fill(history, bank, begun):
    before = STORES / bank / "runs.jsonl"
    earlier = [json.loads(line) for line in before.read_text().splitlines()] if before.exists() else []
    home = RUN / "corpora" / history
    meta = json.loads((home / "meta.json").read_text())
    notes = [json.loads(line) for line in (home / "docs.jsonl").read_text().splitlines()]
    path = f"/v1/default/banks/{urllib.parse.quote(bank)}"
    start()

    def known():
        found, offset = set(), 0
        while True:
            try:
                page = api("GET", f"{path}/documents?limit=100&offset={offset}")
            except urllib.error.HTTPError as error:
                if error.code == 404:
                    return found
                raise
            found |= {d["id"] for d in page["items"]}
            offset += 100
            if offset >= page["total"]:
                return found

    # Notes go in by date, one request after the other: observations are then built in the order things happened.
    for attempt in range(4):
        here = known()
        todo = [n for n in notes if n["path"] not in here]
        for at in range(0, len(todo), BATCH):
            items = [item(n, meta["kind"], meta["about"]) for n in todo[at:at + BATCH]]
            try:
                api("POST", f"{path}/memories", dict(items=items), timeout=4 * 3600)
            except (OSError, urllib.error.HTTPError) as error:
                print(history, "retain failed, will retry:", error, getattr(error, "read", bytes)()[:300], file=sys.stderr)
                time.sleep(10)
                start()
        if not todo:
            break
    retained = time.time()
    missing = sorted({n["path"] for n in notes} - known())

    quiet = 0  # observations are built in the background
    while quiet < 3:
        time.sleep(5)
        stats = api("GET", f"{path}/stats?refresh=true")
        busy = stats["pending_operations"] or stats["operations_by_status"].get("processing")
        if stats["failed_consolidation"] and not busy:
            api("POST", f"{path}/consolidation/recover")
        elif stats["pending_consolidation"] and not busy:
            api("POST", f"{path}/consolidate", {})
        quiet = 0 if busy or stats["pending_consolidation"] or stats["failed_consolidation"] else quiet + 1
    facts, observations = spent(f"hindsight-{bank}"), spent(f"hindsight-{bank}-observations")
    report = dict(tool="hindsight", version=VERSION, history=history, notes=len(notes), missing=missing,
                  seconds=round(time.time() - begun) + sum(run["seconds"] for run in earlier), runs=len(earlier) + 1,
                  retain_seconds=None if earlier else round(retained - begun), load_average=os.getloadavg(),
                  llm_calls=facts["calls"] + observations["calls"],
                  llm_input_tokens=facts["input_tokens"] + observations["input_tokens"],
                  llm_output_tokens=facts["output_tokens"] + observations["output_tokens"],
                  retain=facts, observations=observations, memories=stats["nodes_by_fact_type"], settings=SETTINGS)
    (STORES / bank / "README").write_text(f"Bank {bank} in the shared Postgres at {STORES}/postgres\n")
    if missing:
        sys.exit(f"{history}: {len(missing)} notes could not be loaded: {missing[:5]}")
    (STORES / f"{bank}.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report))


def mcp(history):
    print(json.dumps({"type": "http", "url": f"{URL}/mcp/{urllib.parse.quote(history)}/"}))


if __name__ == "__main__":
    {"start": start, "stop": stop, "load": load, "mcp": mcp}[sys.argv[1]](*sys.argv[2:])
