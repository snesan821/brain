# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["numpy==2.5.5", "pyterrier==1.1.2", "pyterrier-pisa==0.4.9"]
# ///
"""Run three fresh, counterbalanced Brain/PISA pairs on the frozen Quora test set."""
import argparse
import csv
import json
from importlib.metadata import version as package_version
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile

from check_exact import verify_run
from field import cpu_string
from quora_splits import load_split

ROOT = Path(__file__).resolve().parents[1]
BRAIN = "brain-bm25-scored"
BAND = (0.2106, 0.2574)


def package_sensor():
    for label in sorted(Path("/sys/class/hwmon").glob("hwmon*/temp*_label")):
        if label.read_text().strip() == "Package id 0":
            return label.with_name(label.name.replace("_label", "_input"))
    raise ValueError("specify the CPU package sensor with --temperature")


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path, help="parent of quora/corpus.jsonl")
    parser.add_argument("--output", type=Path, help="new directory for raw JSON and CSV results")
    parser.add_argument("--field", type=Path, help="prebuilt field example (also supply --evaluate)")
    parser.add_argument("--evaluate", type=Path, help="prebuilt evaluate example")
    parser.add_argument("--temperature", type=Path)
    args = parser.parse_args()
    if bool(args.field) != bool(args.evaluate):
        parser.error("--field and --evaluate must be supplied together")
    if package_version("pyterrier-pisa") != "0.4.9":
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
    sensor = args.temperature or package_sensor()
    version = subprocess.check_output(["git", "-C", ROOT, "rev-parse", "--short", "HEAD"],
                                      text=True).strip()
    os.sched_setaffinity(0, {5, 6, 13, 14})
    expected = json.loads((ROOT / "bench/quora-exact.json").read_text())
    summary = []
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        work = Path(tmp)
        env = {**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1",
               "NUMBA_NUM_THREADS": "1", "TOKENIZERS_PARALLELISM": "false",
               "IR_DATASETS_HOME": str(work / "ir-datasets")}
        for pair, engines in enumerate([("pisa", BRAIN), (BRAIN, "pisa"), ("pisa", BRAIN)], 1):
            out = output / f"pair-{pair}"
            subprocess.run([sys.executable, ROOT / "bench/field.py", "--data", args.data.resolve(),
                            "--work", work, "--field", field, "--evaluate", evaluate, "--temperature",
                            sensor, "--cutoffs", "10", "--build-runs", "1", "--brain-version", version,
                            "--output", out, "--engines", *engines], env=env, check=True)
            original = args.data if (args.data / "q1000.json").exists() else work / "quora-input"
            queries = load_split(original, "test", verify_corpus=True)
            raw = json.loads((out / f"{BRAIN}.json").read_text())
            if raw["cpus"] != cpu_string():
                raise ValueError("unexpected CPU lane")
            # Compare to the frozen ordered-list fingerprint, including every tie.
            evidence = verify_run(raw, queries, "brain-bm25", expected)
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
            control = metrics["pisa"]["p50_ms"]
            summary.append(dict(pair=pair, order=engines, engines=metrics,
                                ratio=metrics[BRAIN]["p50_ms"] / control,
                                control_in_band=BAND[0] <= control <= BAND[1], **evidence))
        index = work / "score-parity"
        subprocess.run([evaluate, "keyword", args.data.resolve() / "quora/corpus.jsonl", index],
                       env=env, check=True)
        subprocess.run([field, "build-scored", index], env=env, check=True)
        parity = subprocess.check_output([evaluate, "verify-scores", index, work / "queries.json"],
                                         env=env, text=True)
        (output / "pool-parity.json").write_text(parity)
        print(f"Reference IDs and score bits {parity.strip()}")
    print(json.dumps(summary, indent=2))
    (output / "pairs.json").write_text(json.dumps(summary, indent=2) + "\n")
    valid = sum(row["control_in_band"] for row in summary)
    wins = sum(row["ratio"] < 1 for row in summary)
    print(f"In-band controls {valid}/3, Brain serial p50 wins {wins}/3")
    print(f"Median Brain/PISA p50 ratio {median(row['ratio'] for row in summary):.3f}")


if __name__ == "__main__":
    run()
