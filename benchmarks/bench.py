"""Measure warm end-to-end BM25 search with the installed console script."""

import argparse
import json
import math
import os
import platform
import shutil
import sqlite3
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUERY = "greenhouse irrigation"


def generate_notes(corpus, count):
    subjects = (
        "greenhouse irrigation", "kiln ventilation", "map archive",
        "waterwheel bearings", "trail drainage", "orchard pruning",
        "wind tunnel", "paper casting", "rain gauge", "seed inventory",
    )
    corpus.mkdir()
    for number in range(count):
        subject = subjects[number % len(subjects)]
        section = corpus / f"batch-{number // 1000:02d}"
        section.mkdir(exist_ok=True)
        (section / f"2026-10-{number % 28 + 1:02d}-note-{number:05d}.md").write_text(
            f"# Trial {number}\n\nThe {subject} group inspected sample {number}.\n\n"
            f"Decision: repeat the {subject} check after calibration.\n\n"
            f"## Status\n\nThe synthetic trial {number} has a recorded baseline.\n",
            encoding="utf-8",
        )


def measure(brain, corpus, workspace, runs):
    def cli(*args):
        return subprocess.run([brain, "--corpus", str(corpus), *args],
                              cwd=workspace, check=True, capture_output=True, text=True,
                              env={**os.environ, "XDG_DATA_HOME": str(workspace)}).stdout

    start = time.perf_counter()
    indexed = json.loads(cli("index", "--json"))
    index_seconds = time.perf_counter() - start
    if not json.loads(cli("find", QUERY, "--json"))["hits"]:
        raise RuntimeError("benchmark query returned no hits")
    times = []
    for _ in range(runs):
        start = time.perf_counter()
        cli("find", QUERY, "--json")
        times.append((time.perf_counter() - start) * 1000)
    return {
        "notes": indexed["notes"], "chunks": indexed["chunks"], "index_s": round(index_seconds, 3),
        "find_median_ms": round(statistics.median(times), 2),
        "find_p95_ms": round(sorted(times)[math.ceil(runs * 0.95) - 1], 2),
    }


def machine():
    cpu = platform.processor() or platform.machine()
    info = Path("/proc/cpuinfo")
    if info.is_file():
        for line in info.read_text().splitlines():
            if line.startswith("model name"):
                cpu = line.partition(":")[2].strip()
                break
    memory = None
    info = Path("/proc/meminfo")
    if info.is_file():
        for line in info.read_text().splitlines():
            if line.startswith("MemTotal:"):
                memory = round(int(line.split()[1]) / 1024**2, 1)
                break
    return {
        "cpu": cpu, "ram_gib": memory, "os": f"{platform.system()} {platform.release()}",
        "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--brain", default=shutil.which("brain"), help="path to the installed brain executable")
    parser.add_argument("--runs", type=int, default=25, help="timed subprocesses per corpus (default 25)")
    args = parser.parse_args()
    if not args.brain or args.runs < 1:
        parser.error("an installed brain executable and at least one run are required")
    brain = str(Path(args.brain).absolute())
    with tempfile.TemporaryDirectory(prefix="brain-bench-") as directory:
        workspace = Path(directory)
        generated = workspace / "generated"
        generate_notes(generated, 10_000)
        results = {
            "machine": machine(), "query": QUERY, "runs": args.runs,
            "results": {
                "sample": measure(brain, ROOT / "examples" / "notes", workspace, args.runs),
                "generated": measure(brain, generated, workspace, args.runs),
            },
        }
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()