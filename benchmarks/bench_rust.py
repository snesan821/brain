"""Benchmark the installed Python and release Rust brain binaries against rg and SQLite."""

import argparse
import json
import math
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from bench import QUERY, ROOT, generate_notes, machine

RUNS = 20
LARGE_BUDGET_SECONDS = 600
LIKE = """SELECT n.path, c.line FROM chunks c JOIN notes n ON n.id = c.note
          WHERE c.text LIKE '%greenhouse irrigation%';"""


def executable(value):
    found = shutil.which(value)
    if not found:
        raise argparse.ArgumentTypeError(f"executable not found: {value}")
    # Keep a virtual environment's interpreter or entry-point path intact.
    return str(Path(found).absolute())


def prepare_rust(workspace, static):
    env = {**os.environ, "CARGO_TARGET_DIR": str(workspace / "rust-target")}
    rustc = env.get("RUSTC", "rustc")
    info = subprocess.check_output([rustc, "--version", "--verbose"], env=env, text=True)
    host = next(line.removeprefix("host: ") for line in info.splitlines() if line.startswith("host: "))
    if static:
        env.pop("CARGO_ENCODED_RUSTFLAGS", None)
        env["RUSTFLAGS"] = "-C target-feature=+crt-static"
    subprocess.run(
        ["cargo", "build", "--locked", "--release", "--target", host,
         "--manifest-path", str(ROOT / "rust" / "Cargo.toml")],
        cwd=ROOT, env=env, stdout=sys.stderr, check=True,
    )
    name = "brain.exe" if os.name == "nt" else "brain"
    return str(Path(env["CARGO_TARGET_DIR"]) / host / "release" / name)


def prepare_python(workspace):
    source = workspace / "python-source"
    source.mkdir()
    shutil.copytree(ROOT / "src" / "brain_cli", source / "src" / "brain_cli",
                    ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("pyproject.toml", "README.md", "LICENSE"):
        shutil.copyfile(ROOT / name, source / name)

    venv = workspace / "python"
    subprocess.run([sys.executable, "-m", "venv", str(venv)], stdout=sys.stderr, check=True)
    scripts = venv / ("Scripts" if os.name == "nt" else "bin")
    python = scripts / ("python.exe" if os.name == "nt" else "python")
    subprocess.run(
        [python, "-m", "pip", "install", "--disable-pip-version-check", str(source)],
        cwd=workspace, stdout=sys.stderr, check=True,
    )
    return str(scripts / ("brain.exe" if os.name == "nt" else "brain"))


def measure(notes, workspace, rust, python, rg, sqlite):
    stage = workspace / str(notes)
    stage.mkdir()
    corpus = stage / "notes"
    started = time.perf_counter()
    generate_notes(corpus, notes)
    deadline = started + LARGE_BUDGET_SECONDS if notes == 100_000 else None
    env = {
        key: value for key, value in os.environ.items()
        if not key.startswith("BRAIN_") and key not in {"PYTHONPATH", "RIPGREP_CONFIG_PATH"}
    }

    def run(*command):
        remaining = None if deadline is None else max(0.001, deadline - time.perf_counter())
        return subprocess.run(
            command, cwd=stage, env=env, check=True, capture_output=True, timeout=remaining,
        ).stdout

    databases = {name: stage / f"{name}.sqlite3" for name in ("rust", "python")}
    commands = {
        name: (binary, "--corpus", str(corpus), "--db", str(databases[name]))
        for name, binary in (("rust", rust), ("python", python))
    }
    timings = {}
    for name, command in commands.items():
        before = time.perf_counter()
        indexed = json.loads(run(*command, "index", "--json"))
        timings[name] = time.perf_counter() - before
        if (indexed["notes"], indexed["chunks"]) != (notes, notes * 5):
            raise RuntimeError(f"{name} indexed an unexpected number of notes or passages")

    queries = {
        **{name: (*command, "find", QUERY, "--json") for name, command in commands.items()},
        "rg": (rg, "-i", "-n", "--color", "never", "--", QUERY, str(corpus)),
        "sqlite_like": (sqlite, "-batch", "-noheader", "-readonly", "-init", os.devnull,
                        str(databases["python"]), LIKE),
    }
    warm = {name: run(*command) for name, command in queries.items()}
    if json.loads(warm["rust"]) != json.loads(warm["python"]) or not json.loads(warm["rust"])["hits"]:
        raise RuntimeError("Rust and Python must return the same nonempty search result")
    if not warm["rg"] or not warm["sqlite_like"]:
        raise RuntimeError("baseline searches must return matches")

    samples = {name: [] for name in queries}
    for _ in range(RUNS):
        for name, command in queries.items():
            before = time.perf_counter()
            run(*command)
            samples[name].append((time.perf_counter() - before) * 1000)

    return {
        "notes": notes,
        "passages": notes * 5,
        "index_seconds": {name: round(seconds, 3) for name, seconds in timings.items()},
        "query_ms": {
            name: {"median": round(statistics.median(values), 2),
                   "p90": round(sorted(values)[math.ceil(RUNS * 0.9) - 1], 2)}
            for name, values in samples.items()
        },
        "elapsed_seconds": round(time.perf_counter() - started, 3),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    rust_source = parser.add_mutually_exclusive_group()
    rust_source.add_argument("--rust", type=executable, help="use an existing release Rust brain binary")
    rust_source.add_argument("--static", action="store_true", help="build Rust with a static C runtime")
    parser.add_argument("--python-brain", type=executable, help="use an existing Python brain entry point")
    parser.add_argument("--notes", nargs="+", type=int, choices=(10_000, 100_000),
                        default=(10_000, 100_000), help="number of notes per generated corpus")
    args = parser.parse_args()
    rg = executable("rg")
    sqlite = executable("sqlite3")
    with tempfile.TemporaryDirectory(prefix="brain-rust-bench-") as directory:
        workspace = Path(directory)
        rust = args.rust or prepare_rust(workspace, args.static)
        python = args.python_brain or prepare_python(workspace)
        rust_binary_bytes = Path(rust).stat().st_size
        results = []
        for notes in dict.fromkeys(args.notes):
            try:
                results.append(measure(notes, workspace, rust, python, rg, sqlite))
            except subprocess.TimeoutExpired:
                if notes != 100_000:
                    raise
                results.append({"notes": notes, "skipped": "exceeded 600-second budget"})
    print(json.dumps({
        "machine": machine(), "query": QUERY, "warmups": 1, "runs": RUNS,
        "rust_binary_bytes": rust_binary_bytes, "results": results,
    }, indent=2))


if __name__ == "__main__":
    main()
