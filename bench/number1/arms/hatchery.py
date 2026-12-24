"""Hatchery's raw log with SQL tools (github.com/clavia-labs/agent-memory-benchmarks): load HISTORY | mcp HISTORY | setup

Their `sessions` library runs unchanged from their repository (lib/sessions.ts on Tardigrade, with bun): one SQLite file per
session, synced into index.sqlite with FTS5 (porter unicode61). It is the library they use when a question spans many
sessions (LongMemEval). Loading uses no language model. The bridge below only carries their four tools over MCP stdio.
"""
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

RUN = Path(os.environ.get("NUMBER1_RUN", "number1-run")).resolve()
HOME, STORES = RUN / "tools/hatchery", RUN / "stores/hatchery"
REPO, BUN, BRIDGE = HOME / "src", HOME / "bunpkg/node_modules/.bin/bun", HOME / "src/number1-bridge.ts"
COMMIT, TARDIGRADE, BUN_VERSION = "69d7a69018ba955dbdb06103ea4edf31445393f8", "593ca911a6e5f136e07e0fd1237e6898dcbfd7d2", "1.5.0"
ENV = {"HOME": str(HOME), "XDG_CACHE_HOME": str(HOME / ".cache"), "BUN_INSTALL": str(HOME / "bun"), "DO_NOT_TRACK": "1",
       "BUN_INSTALL_CACHE_DIR": str(HOME / ".buncache"), "npm_config_cache": str(HOME / ".npm"), "CUDA_VISIBLE_DEVICES": ""}
MAX_CHARS = 12_000  # their maxRecordChars is 32,768 per call; the test allows about 3,000 tokens per call
PIECE = 8_000       # a longer single text is stored as several consecutive turns, so that sessions_read can reach all of it

TYPESCRIPT = r'''
import { libraryBindings, libraryImplementations, toolsFromLibraries } from "@clavia/tardigrade-libraries"
import { Cause, Effect, Exit, Layer } from "effect"
import { readFileSync } from "node:fs"
import { join } from "node:path"
import { createInterface } from "node:readline"
import { multiSessionLog, multiSessionLogLayer, syncSessionsToGlobalIndex, writeSessionDb } from "./lib/sessions"

const [mode, store, extra] = process.argv.slice(2) as [string, string, string]
const sessionsDir = join(store, "sessions"), indexPath = join(store, "index.sqlite")

if (mode === "load") {
  for (const session of JSON.parse(readFileSync(extra, "utf-8"))) writeSessionDb(sessionsDir, session)
  console.log(JSON.stringify(syncSessionsToGlobalIndex(sessionsDir, indexPath)))
} else {
  // The sentences about the log from the system prompt of their LongMemEval runner (benchmarks/longmemeval-v1/sessions.ts).
  const instructions = [
    "Each past session is stored verbatim in its own SQLite log and synced into a cross-session index.",
    "Use sessions_search (FTS5), sessions_read (read turns from a session DB), sessions_list (chronological session overview), and sessions_query (read-only SQL over sessions and turns) to find the exact evidence.",
    "For multi-session, temporal, or knowledge-update questions, check session dates and verify whether later sessions updated earlier facts.",
  ].join("\n")
  const libs = [multiSessionLog] as const
  const layer = libraryBindings(libs).pipe(Layer.provide(multiSessionLogLayer(sessionsDir, indexPath, { maxRecordChars: Number(extra) })))
  // Their prompts, tool texts and article all write sessions_search; the code joins the two words with "__".
  const tools = new Map(toolsFromLibraries(libraryImplementations(libs)).map(tool => [tool.spec.name.replace("__", "_"), tool] as const))
  const answer = async (method: string, params: any) => {
    if (method === "initialize") return {
      protocolVersion: params.protocolVersion, capabilities: { tools: {} }, serverInfo: { name: "sessions", version: "0.1.0" }, instructions,
    }
    if (method === "ping") return {}
    if (method === "tools/list") return { tools: [...tools].map(([name, { spec }]) => ({
      name, description: spec.description.replace("sessions\n", ""), inputSchema: spec.inputSchema, annotations: spec.annotations,
    })) }
    if (method !== "tools/call") throw new Error(`Method not found: ${method}`)
    const tool = tools.get(params.name)
    if (!tool) throw new Error(`Unknown tool: ${params.name}`)
    const call = { callId: "mcp", name: tool.spec.name, input: params.arguments ?? {} }
    const exit = await Effect.runPromiseExit((tool.execute(call.input, call) as Effect.Effect<any, Error, any>).pipe(Effect.provide(layer)) as Effect.Effect<any, Error>)
    if (Exit.isFailure(exit)) return { isError: true, content: [{ type: "text", text: String(Cause.squash(exit.cause)) }] }
    const value = exit.value.value
    return { content: value.content ?? [{ type: "text", text: JSON.stringify(value) }] }  // a Tardigrade result has the same content parts
  }
  for await (const line of createInterface({ input: process.stdin })) {
    if (!line.trim()) continue
    const { id, method, params } = JSON.parse(line)
    if (id === undefined) continue
    const reply = await answer(method, params ?? {}).then(result => ({ result }), error => ({ error: { code: -32603, message: String(error?.message ?? error) } }))
    process.stdout.write(JSON.stringify({ jsonrpc: "2.0", id, ...reply }) + "\n")
  }
}
'''


def run(*command, **options):
    return subprocess.run([str(part) for part in command], check=True, text=True, env={**os.environ, **ENV,
                          "PATH": f"{BUN.parent}:{os.environ['PATH']}"}, **options)


def setup():
    HOME.mkdir(parents=True, exist_ok=True)
    if not BUN.exists():
        run("npm", "install", "--prefix", HOME / "bunpkg", "--no-audit", "--no-fund", f"bun@{BUN_VERSION}", stdout=sys.stderr)
    if not REPO.exists():
        run("git", "clone", "-q", "https://github.com/clavia-labs/agent-memory-benchmarks", REPO)
        run("git", "-C", REPO, "checkout", "-q", COMMIT)
    if not (REPO / "node_modules").exists():
        run(BUN, "run", "scripts/setup.ts", "--fresh", cwd=REPO, stdout=sys.stderr)
    if not BRIDGE.exists() or BRIDGE.read_text() != TYPESCRIPT:
        fresh = BRIDGE.with_suffix(f".{os.getpid()}")
        fresh.write_text(TYPESCRIPT)
        fresh.replace(BRIDGE)


def pieces(text):
    """The text in parts of at most PIECE characters, cut at a paragraph, line or word if there is one. Nothing is lost."""
    while len(text) > PIECE:
        cut = next((at + len(mark) for mark in ("\n\n", "\n", " ") if (at := text.rfind(mark, PIECE // 2, PIECE - 2)) > 0), PIECE)
        yield text[:cut]
        text = text[cut:]
    yield text


def session(number, doc, kind):
    if not doc["turns"]:
        turns = [("user", doc["text"])]
    elif kind == "assistant_chat":
        turns = [(speaker, text) for speaker, _, text in doc["turns"]]
    else:  # their roles are only user and assistant: the name and time of a group chat stand in the text, where search finds them
        speaker, clock, text = doc["turns"][0]
        head = re.sub(r"\A---\n.*?\n---\n", "", doc["text"].split(f"**{speaker}** {clock}: {text}", 1)[0], flags=re.S).strip()
        turns = [("user", head)] + [("user", f"{speaker} {clock}: {text}") for speaker, clock, text in doc["turns"]]
    return dict(sessionIndex=number, sessionId=doc["path"].removesuffix(".md"),
                date=datetime.date.fromisoformat(doc["date"][:10]).strftime("%Y/%m/%d (%a)"),  # the date form of LongMemEval and the tool texts
                turns=[dict(role=role, content=part) for role, text in turns for part in pieces(text)])


def load(history):
    setup()
    start = time.perf_counter()
    corpus, store, fresh = RUN / "corpora" / history, STORES / history, STORES / f"{history}.new"
    kind = json.loads((corpus / "meta.json").read_text())["kind"]
    docs = [json.loads(line) for line in (corpus / "docs.jsonl").open()]
    shutil.rmtree(fresh, ignore_errors=True)
    fresh.mkdir(parents=True)
    records = fresh / "records.json"
    records.write_text(json.dumps([session(number, doc, kind) for number, doc in enumerate(docs, 1)], ensure_ascii=False))
    synced = json.loads(run(BUN, BRIDGE, "load", fresh, records, capture_output=True).stdout.splitlines()[-1])
    if synced["syncedSessions"] != len(docs):
        raise SystemExit(f"{synced} for {len(docs)} notes")
    records.unlink()
    shutil.rmtree(store, ignore_errors=True)
    fresh.rename(store)
    (STORES / f"{history}.json").write_text(json.dumps(dict(
        tool="hatchery", version=f"agent-memory-benchmarks {COMMIT[:8]}, tardigrade {TARDIGRADE[:8]}, bun {BUN_VERSION}", history=history,
        notes=len(docs), turns=synced["syncedTurns"], seconds=round(time.perf_counter() - start, 2), llm_calls=0, llm_input_tokens=0,
        llm_output_tokens=0, settings=dict(library="sessions", tokenizer="porter unicode61", maxRecordChars=MAX_CHARS, other="their defaults")), indent=1))


def mcp(history):
    setup()
    print(json.dumps(dict(command=str(BUN), args=[str(BRIDGE), "mcp", str(STORES / history), str(MAX_CHARS)], env=ENV)))


if __name__ == "__main__":
    command, *histories = sys.argv[1:]
    if command == "setup":
        setup()
    elif command in ("load", "mcp"):
        for name in histories:
            globals()[command](name)
    elif command not in ("start", "stop"):  # no service: the MCP server is a process of the agent
        raise SystemExit(__doc__)
