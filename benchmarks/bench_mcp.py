"""Time search calls through brain mcp over stdio on a generated corpus.

Starts one server with the official MCP client, waits for its first index, then times
--calls search calls (default 100) after --warmup calls. Each time covers the request,
the search, and the JSON reply, measured in this process.
"""

import argparse
import json
import math
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

import anyio
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from bench import QUERY, ROOT, generate_notes, machine


def percentile(values, share):
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


async def measure(corpus, workspace, calls, warmup, limit):
    env = {"PYTHONPATH": str(ROOT / "src"), "HOME": str(workspace), "PATH": os.environ.get("PATH", ""),
           "XDG_DATA_HOME": str(workspace / "data"), "XDG_CONFIG_HOME": str(workspace / "config")}
    params = StdioServerParameters(command=sys.executable, cwd=str(workspace), env=env,
                                   args=["-m", "brain_cli", "--corpus", str(corpus), "mcp"])
    started = time.perf_counter()
    async with Client(params) as client:
        connected = time.perf_counter() - started
        first = await client.call_tool("stats", {})
        ready = time.perf_counter() - started
        assert not first.is_error, first.content
        for _ in range(warmup):
            await client.call_tool("search", {"query": QUERY, "limit": limit})
        timings, hits = [], None
        for _ in range(calls):
            began = time.perf_counter()
            result = await client.call_tool("search", {"query": QUERY, "limit": limit})
            timings.append((time.perf_counter() - began) * 1000)
            assert not result.is_error, result.content
            hits = len(result.structured_content["hits"])
    return {"notes": first.structured_content["notes"], "passages": first.structured_content["chunks"],
            "connect_s": round(connected, 3), "first_index_s": round(ready, 3), "calls": calls, "hits": hits,
            "p50_ms": round(statistics.median(timings), 2), "p95_ms": round(percentile(timings, 0.95), 2),
            "min_ms": round(min(timings), 2), "max_ms": round(max(timings), 2)}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--notes", type=int, default=10_000)
    parser.add_argument("--calls", type=int, default=100)
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="brain-mcp-bench-") as directory:
        workspace = Path(directory)
        corpus = workspace / "notes"
        generate_notes(corpus, args.notes)
        result = anyio.run(measure, corpus, workspace, args.calls, args.warmup, args.limit)
    print(json.dumps({"machine": machine(), "query": QUERY, **result}, indent=2))


if __name__ == "__main__":
    main()
