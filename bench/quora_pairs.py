# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["numpy==2.5.5", "pyterrier==1.1.2", "pyterrier-pisa==0.4.9"]
# ///
"""Run three fresh, counterbalanced Brain/PISA pairs on the frozen Quora test set."""
import argparse
import csv
import hashlib
import json
from importlib.metadata import version as package_version
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile
import time

from check_exact import verify_run
from field import PRUNED_BRAIN, SIMD_BRAIN, cpu_string, quora

ROOT = Path(__file__).resolve().parents[1]
BRAIN = "brain-bm25-scored"
BAND = (0.2106, 0.2574)


def pin_cpus():
    # Respect a four-CPU taskset supplied by the caller for both engines.
    if len(os.sched_getaffinity(0)) != 4:
        os.sched_setaffinity(0, {5, 6, 13, 14})


def package_sensor():
    for label in sorted(Path("/sys/class/hwmon").glob("hwmon*/temp*_label")):
        if label.read_text().strip() == "Package id 0":
            return label.with_name(label.name.replace("_label", "_input"))
    raise ValueError("specify the CPU package sensor with --temperature")


def measured_metrics(out, engines):
    with (out / "results.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    metrics = {}
    for engine in engines:
        serial = next(row for row in rows if row["engine"] == engine
                      and row["clients"] == "1" and row["run"] == "median")
        parallel = next(row for row in rows if row["engine"] == engine
                        and row["clients"] == "16" and row["run"] == "median")
        build = next(row for row in rows if row["engine"] == engine and row["run"] == "build-1")
        metrics[engine] = {k: float(serial[k]) for k in ("p50_ms", "p95_ms", "p99_ms", "ndcg10")}
        metrics[engine].update(qps16=float(parallel["qps"]), index_bytes=int(build["index_bytes"]))
    return metrics


def verify_scores(args, output, field, evaluate, expected, env):
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        work = Path(tmp)
        dataset, corpus, queries, _ = quora(args.data, work, "test")
        raw = work / "queries.json"
        ranks = work / "rankings.json"
        raw.write_text(json.dumps([row["text"] for row in queries]))
        index = work / "score-parity"
        subprocess.run([evaluate, "keyword", corpus, index], env=env, check=True)
        subprocess.run([field, "build-scored", index], env=env, check=True)
        flags = ["--prune-bm25"] if args.prune_bm25 else []
        if args.simd_scores:
            flags.append("--simd-scores")
        if args.full_depth:
            flags.append("--full-depth")
        parity = json.loads(subprocess.check_output(
            [evaluate, "verify-scores", index, raw, "--rankings", ranks, *flags], env=env,
        ))
        evidence = verify_run(
            dict(dataset=dataset, split="test", result=[dict(k=10, rankings=json.loads(ranks.read_text()))]),
            queries, "brain-bm25", expected,
        )
        parity.update(evidence, index_bytes=sum(p.stat().st_size for p in index.rglob("*") if p.is_file()))
    (output / "pool-parity.json").write_text(json.dumps(parity, indent=2) + "\n")
    print(f"Reference IDs and score bits {parity}", flush=True)


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path, help="parent of quora/corpus.jsonl")
    parser.add_argument("--output", type=Path, help="new directory for raw JSON and CSV results")
    parser.add_argument("--field", type=Path, help="prebuilt field example (also supply --evaluate)")
    parser.add_argument("--evaluate", type=Path, help="prebuilt evaluate example")
    parser.add_argument("--temperature", type=Path)
    parser.add_argument("--prune-bm25", action="store_true")
    parser.add_argument("--simd-scores", action="store_true", help="use SIMD on the pruned reader")
    parser.add_argument("--parity-only", action="store_true", help="verify ranks and score bits without timing")
    parser.add_argument("--full-depth", action="store_true", help="compare with the all-matches reference")
    args = parser.parse_args()
    if args.simd_scores and not args.prune_bm25:
        parser.error("--simd-scores requires --prune-bm25")
    if args.full_depth and not args.parity_only:
        parser.error("--full-depth requires --parity-only")
    if bool(args.field) != bool(args.evaluate):
        parser.error("--field and --evaluate must be supplied together")
    if not args.parity_only and package_version("pyterrier-pisa") != "0.4.9":
        parser.error("the registered PISA control requires pyterrier-pisa==0.4.9")
    if args.field:
        field, evaluate = args.field.resolve(), args.evaluate.resolve()
    else:
        manifest = ROOT / "rust/Cargo.toml"
        subprocess.run(["cargo", "build", "--locked", "--release", "--manifest-path", manifest,
                        "--example", "field", "--example", "evaluate"], check=True)
        metadata = subprocess.check_output(["cargo", "metadata", "--no-deps", "--format-version", "1",
                                            "--manifest-path", manifest])
        examples = Path(json.loads(metadata)["target_directory"]) / "release/examples"
        field, evaluate = examples / "field", examples / "evaluate"
    if args.output:
        output = args.output.resolve()
        output.mkdir(parents=True, exist_ok=False)
    else:
        output = Path(tempfile.mkdtemp(prefix="quora-pairs-"))
    print(f"Results in {output}", flush=True)
    version = subprocess.check_output(["git", "-C", ROOT, "rev-parse", "--short", "HEAD"],
                                      text=True).strip()
    pin_cpus()
    expected = json.loads((ROOT / "bench/quora-exact.json").read_text())
    with field.open("rb") as executable:
        binary_hash = hashlib.file_digest(executable, "sha256").hexdigest()
    metadata = dict(checkout=version, field_sha256=binary_hash, cpus=cpu_string(),
                    shared_host=os.getenv("BRAIN_BENCH_SHARED_HOST") == "1",
                    prune_bm25=args.prune_bm25, simd_scores=args.simd_scores)
    (output / "environment.json").write_text(json.dumps(metadata, indent=2) + "\n")
    env = {**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1",
           "NUMBA_NUM_THREADS": "1", "TOKENIZERS_PARALLELISM": "false"}
    if args.parity_only:
        verify_scores(args, output, field, evaluate, expected, env)
        return
    sensor = args.temperature or package_sensor()
    brain = PRUNED_BRAIN if args.prune_bm25 else BRAIN
    if args.simd_scores:
        brain = SIMD_BRAIN
    if args.field:
        version = f"prebuilt-{binary_hash[:12]}"
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        work = Path(tmp)
        env["IR_DATASETS_HOME"] = str(work / "ir-datasets")
        _, _, queries, _ = quora(args.data, work, "test")
        for attempt in range(1, 5):
            trio = output / f"trio-{attempt}"
            summary = []
            for pair, engines in enumerate([("pisa", brain), (brain, "pisa"), ("pisa", brain)], 1):
                out = trio / f"pair-{pair}"
                subprocess.run([sys.executable, ROOT / "bench/field.py", "--data", args.data.resolve(),
                                "--work", work, "--field", field, "--evaluate", evaluate, "--temperature",
                                sensor, "--cutoffs", "10", "--build-runs", "1", "--brain-version", version,
                                "--output", out, "--engines", *engines], env=env, check=True)
                raw = json.loads((out / f"{brain}.json").read_text())
                if raw["cpus"] != cpu_string():
                    raise ValueError("unexpected CPU lane")
                # Compare to the frozen ordered-list fingerprint, including every tie.
                evidence = verify_run(raw, queries, "brain-bm25", expected)
                metrics = measured_metrics(out, engines)
                control = metrics["pisa"]["p50_ms"]
                summary.append(dict(pair=pair, order=engines, engines=metrics,
                                    ratio=metrics[brain]["p50_ms"] / control,
                                    control_in_band=BAND[0] <= control <= BAND[1], **evidence))
                (trio / "pairs.json").write_text(json.dumps(summary, indent=2) + "\n")
            valid = sum(row["control_in_band"] for row in summary)
            wins = sum(row["ratio"] < 1 for row in summary)
            ratio = median(row["ratio"] for row in summary)
            print(f"Trio {attempt}, in-band controls {valid}/3, Brain p50 wins {wins}/3, "
                  f"median p50 ratio {ratio:.3f}", flush=True)
            if valid == 3 or attempt == 4:
                break
            print("Cooling down for ten minutes before repeating the frozen trio", flush=True)
            time.sleep(600)
    verify_scores(args, output, field, evaluate, expected, env)


if __name__ == "__main__":
    run()
