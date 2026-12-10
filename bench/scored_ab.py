"""Compare two scored-replay executables on one frozen Quora snapshot."""

import argparse
import fcntl
import hashlib
import json
from pathlib import Path
from statistics import median
import subprocess
import tempfile

from check_exact import evidence_for
from field import cpu_string, normalize, percentile, quora


def replay(binary, index, texts, depth, *flags):
    return json.loads(subprocess.check_output(
        [binary, "scored-replay", index, texts, "--limit", str(depth), *flags]
    ))


def require_equal(reference, candidate, queries, depth):
    for before, after, query in zip(reference, candidate, queries, strict=True):
        if before != after:
            raise ValueError(f"BM25 IDs or score bits differ for query {query['id']} at depth {depth}")


def timed_pairs(commands, index, texts, queries, reference):
    passes = []
    # Use the same host lock as the other quiet Quora benchmarks.
    lockpath = Path(tempfile.gettempdir()) / "brain-retrieval-benchmark.lock"
    with lockpath.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for pair in range(5):
            for engine in (("old", "new") if pair % 2 == 0 else ("new", "old")):
                load = float(Path("/proc/loadavg").read_text().split()[1])
                if load >= 8:
                    raise RuntimeError(f"five-minute load {load} is at least 8")
                binary, flags = commands[engine]
                result = replay(binary, index, texts, 11, *flags, "--timing")
                require_equal(reference, result["hits"], queries, 11)
                sample = result["pass"]
                passes.append(dict(pair=pair + 1, engine=engine, gate_load5=load,
                                   before=sample["before"], after=sample["after"],
                                   p50_ms=percentile(sample["milliseconds"], 50),
                                   p99_ms=percentile(sample["milliseconds"], 99)))
    return {"passes": passes, "median": {
        engine: {key: median(p[key] for p in passes if p["engine"] == engine)
                 for key in ("p50_ms", "p99_ms")}
        for engine in commands
    }}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path, help="frozen BEIR input containing quora/corpus.jsonl")
    parser.add_argument("index", type=Path, help="scored index shared by both binaries")
    parser.add_argument("old", type=Path, help="reference evaluate executable with scored-replay")
    parser.add_argument("new", type=Path, help="evaluate executable with the SIMD score filter")
    parser.add_argument("--timing", action="store_true", help="also run five warm serial A/B pairs")
    args = parser.parse_args()
    commands = {"old": (args.old.resolve(), []), "new": (args.new.resolve(), ["--simd-scores"])}
    expected = json.loads(Path(__file__).with_name("quora-exact.json").read_text())
    report = {"cpus": cpu_string(), "score_bits_sha256": {}}
    with tempfile.TemporaryDirectory() as workspace:
        args.work, args.split = Path(workspace), "test"
        _, _, queries, _ = quora(args)
        report["queries"] = len(queries)
        texts = args.work / "queries.json"
        texts.write_text(json.dumps([q["text"] for q in queries]))
        references = {}
        for depth in (11, 32):
            reference = references[depth] = replay(commands["old"][0], args.index, texts, depth)["hits"]
            for flags in ([], commands["new"][1]):
                candidate = replay(commands["new"][0], args.index, texts, depth, *flags)["hits"]
                require_equal(reference, candidate, queries, depth)
            raw = json.dumps(reference, separators=(",", ":")).encode()
            report["score_bits_sha256"][depth] = hashlib.sha256(raw).hexdigest()
        top_ten = [normalize([doc for doc, _ in hits], q, 10, True)
                   for hits, q in zip(references[11], queries, strict=True)]
        report["top_ten"] = evidence_for(top_ten, queries, "brain-bm25", expected)
        if args.timing:
            report["timing"] = timed_pairs(commands, args.index, texts, queries, references[11])
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
