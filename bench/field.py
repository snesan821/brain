"""Build indexes and measure public retrieval engines on a fixed split."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from itertools import combinations
import csv
import fcntl
import gzip
import importlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import random
import shutil
import sqlite3
from statistics import mean, median
import subprocess
import tempfile
import threading
import time
from zipfile import ZipFile

from field_engines import EMBEDDED, HTTP, docker_engine, rows
from quora_splits import load_split, qrels as read_qrels

NATIVE = {"brain": "keyword", "brain-bm25": "bm25", "brain-hybrid": "hybrid"}
SCORED_BRAIN = {f"{engine}-scored": mode for engine, mode in NATIVE.items()}
PRUNED_BRAIN = "brain-bm25-pruned"
SIMD_BRAIN = "brain-bm25-pruned-simd"
SCORED_BRAIN.update({PRUNED_BRAIN: "bm25", SIMD_BRAIN: "bm25"})
NATIVE.update(SCORED_BRAIN)
HYBRID = {engine for engine, mode in NATIVE.items() if mode == "hybrid"}
DISK_FLOOR = 15 * 1024**3
MSMARCO_FULL = 8_841_823
FIELDS = ("dataset", "split", "engine", "version", "transport", "cpus", "k", "clients", "run",
          "queries", "seconds", "p50_ms", "p95_ms", "p99_ms", "qps", "build_seconds",
          "index_bytes", "ndcg10", "recall100", "exact_vs_brain", "overlap_vs_brain",
          "load1_before", "load5_before", "load15_before", "cpu_c_before",
          "load1_after", "load5_after", "load15_after", "cpu_c_after")


def disk(path, needed=0):
    if shutil.disk_usage(path).free - needed < DISK_FLOOR:
        raise RuntimeError(f"available disk minus {needed} bytes would fall below 15 GiB")


def shared_host():
    return os.environ.get("BRAIN_BENCH_SHARED_HOST") == "1"


def wait_for_load():
    deadline = time.monotonic() + 1800
    while os.getloadavg()[1] >= 8 and not shared_host():
        if time.monotonic() >= deadline:
            raise RuntimeError("five-minute load did not drop below 8 within 30 minutes")
        time.sleep(1)


def observe(sensor):
    load = os.getloadavg()
    if load[1] >= 8 and not shared_host():
        raise RuntimeError(f"five-minute load is at least 8: {load}")
    return {"load": load, "temp_c": int(sensor.read_text()) / 1000}


def command(*args):
    return subprocess.check_output(list(map(str, args)))


def quora(data, work, split):
    data = data.resolve()
    if not (data / "q1000.json").exists():
        quora_dir = data / "quora"
        relevant = read_qrels(quora_dir / "qrels/test.tsv")
        texts = {row["_id"]: row["text"] for row in rows(quora_dir / "queries.jsonl")}
        ids = sorted(relevant, key=int)
        random.Random(42).shuffle(ids)
        data = work / "quora-input"
        data.mkdir(exist_ok=True)
        link = data / "quora"
        if link.is_symlink():
            link.unlink()
        link.symlink_to(quora_dir, target_is_directory=True)
        (data / "q1000.json").write_text(
            json.dumps([dict(id=i, text=texts[i], rel=relevant[i]) for i in ids[:1000]]),
            encoding="utf-8",
        )
    queries = load_split(data, split, verify_corpus=True)
    return "BEIR Quora", data / "quora/corpus.jsonl", queries, True


def msmarco(args):
    with ZipFile(args.msmarco) as archive:
        with archive.open("msmarco/qrels/test.tsv") as stream:
            qrels = {}
            for raw in list(stream)[1:]:
                query, doc, value = raw.decode().split()
                if int(value) > 0:
                    qrels.setdefault(query, {})[doc] = int(value)
        ids = sorted(qrels, key=int)
        random.Random(42).shuffle(ids)
        ids = ids[:1000]
        sources = set(ids)
        with archive.open("msmarco/queries.jsonl") as stream:
            texts = {row["_id"]: row["text"] for row in map(json.loads, stream)
                     if row["_id"] in sources}
        corpus = args.work / f"msmarco-{args.passages}.jsonl"
        needs_raw = any(engine in NATIVE for engine in args.engines)
        encoded = args.work / f"encoded-{corpus.stem}.jsonl.gz"
        if args.passages != MSMARCO_FULL and not corpus.exists() and (needs_raw or not encoded.exists()):
            disk(args.work, 900_000_000)
            temp = corpus.with_suffix(".tmp")
            try:
                with archive.open("msmarco/corpus.jsonl") as stream, temp.open("wb") as out:
                    for _ in range(args.passages):
                        out.write(next(stream))
                temp.rename(corpus)
            finally:
                temp.unlink(missing_ok=True)
    dataset = f"BEIR MS MARCO prefix-{args.passages:,}" if args.passages == 2_000_000 else "BEIR MS MARCO"
    return dataset, corpus, [dict(id=q, text=texts[q], rel=qrels[q]) for q in ids], False


@contextmanager
def corpus_input(args, corpus):
    if args.msmarco and args.passages == MSMARCO_FULL:
        with subprocess.Popen(
            ["unzip", "-p", args.msmarco, "msmarco/corpus.jsonl"], stdout=subprocess.PIPE
        ) as unpack:
            try:
                yield "/dev/stdin", unpack.stdout
            except BaseException:
                unpack.terminate()
                raise
            finally:
                unpack.stdout.close()
            if unpack.wait():
                raise RuntimeError("MS MARCO corpus decompression failed")
    else:
        yield corpus, None


def encode_inputs(args, corpus, queries, *, native_only=False):
    field, directory, compact = args.field, args.work, bool(args.msmarco)
    source = directory / (f"encoded-{corpus.stem}.jsonl.gz" if compact else "encoded.jsonl")
    raw_queries = directory / "queries.json"
    raw_queries.write_text(json.dumps([q["text"] for q in queries]), encoding="utf-8")
    if native_only:
        return None, raw_queries, []
    query_source = directory / "query-input.jsonl"
    query_terms = directory / "query-terms.jsonl"
    with query_source.open("w", encoding="utf-8") as out:
        for query in queries:
            out.write(json.dumps({"_id": query["id"], "text": query["text"]}) + "\n")
    if source.exists() and corpus.exists() and source.stat().st_mtime < corpus.stat().st_mtime:
        source.unlink()
    vocabulary = source.with_suffix(".vocabulary.json") if compact else directory / "vocabulary.json"
    if not source.exists():
        disk(directory, 16_000_000)
        terms_to_ids = {}
        temp = source.with_suffix(".tmp")
        open_source = gzip.open if compact else open
        write_options = {"compresslevel": 1} if compact else {}
        with corpus_input(args, corpus) as (input_path, stdin):
            with subprocess.Popen([field, "analyze", input_path, "/dev/stdout"], stdin=stdin,
                                  stdout=subprocess.PIPE, text=True, encoding="utf-8") as proc:
                try:
                    with open_source(temp, "wt", encoding="utf-8", **write_options) as out:
                        for count, (doc, terms) in enumerate(map(json.loads, proc.stdout)):
                            if count % 4096 == 0:
                                disk(directory, 16_000_000)
                            tokens = " ".join(
                                f"t{terms_to_ids.setdefault(term, len(terms_to_ids)):07x}" for term in terms
                            )
                            out.write(json.dumps([int(doc), tokens]) + "\n")
                except Exception:
                    proc.terminate()
                    temp.unlink(missing_ok=True)
                    raise
                if proc.wait():
                    temp.unlink(missing_ok=True)
                    raise RuntimeError("corpus analysis failed")
        vocabulary.write_text(json.dumps(terms_to_ids), encoding="utf-8")
        temp.rename(source)
    terms_to_ids = json.loads(vocabulary.read_text(encoding="utf-8"))
    command(field, "analyze", query_source, query_terms, "--token-limit", "64")
    encoded = [" ".join(f"t{terms_to_ids.setdefault(term, len(terms_to_ids)):07x}" for term in terms)
               for _, terms in rows(query_terms)]
    return source, raw_queries, encoded


def percentile(values, p):
    return sorted(values)[round(p / 100 * (len(values) - 1))]


def run_pass(search, queries, k, clients, temperature):
    before = observe(temperature)
    if clients == 1:
        latencies = []
        start = time.perf_counter()
        for query in queries:
            query_start = time.perf_counter_ns()
            search(query, k)
            latencies.append((time.perf_counter_ns() - query_start) / 1e6)
        seconds = time.perf_counter() - start
    else:
        latencies = []
        ready = threading.Barrier(clients + 1)

        def worker(offset):
            ready.wait()
            for query in queries[offset::clients]:
                search(query, k)

        with ThreadPoolExecutor(max_workers=clients) as executor:
            work = [executor.submit(worker, i) for i in range(clients)]
            start = time.perf_counter()
            ready.wait()
            for task in work:
                task.result()
            seconds = time.perf_counter() - start
    return {"clients": clients, "before": before, "after": observe(temperature),
            "seconds": seconds, "milliseconds": latencies}


def run_search(search, queries, cutoffs, remove_self, temperature):
    results = []
    for k in cutoffs:
        get = k + remove_self
        observe(temperature)
        ranks = [search(text, get) for text in queries]
        passes = [run_pass(search, queries, get, clients, temperature)
                  for clients in [1, 8, 16] for _ in range(3)]
        results.append({"k": k, "rankings": ranks, "passes": passes})
    return results


def open_and_build(engine, directory, source, corpus, args):
    def size(index):
        return sum(p.stat().st_size for p in index.rglob("*") if p.is_file())

    if engine in NATIVE:
        with corpus_input(args, corpus) as (input_path, stdin):
            subprocess.run([args.evaluate, "keyword", input_path, directory], stdin=stdin, check=True)
        if engine in SCORED_BRAIN:
            subprocess.run([args.field, "build-scored", directory], check=True)
        if engine in HYBRID:
            if args.model is None or args.graph is None:
                raise ValueError("Brain hybrid needs --model and --graph")
            os.link(args.graph, directory / "passages.usearch")
        return size(directory)
    if engine in EMBEDDED:
        EMBEDDED[engine][0](source, directory)
        if engine == "pisa":
            EMBEDDED[engine][1](directory)  # Materialize the compressed query index and bounds.
        return size(directory)
    raise ValueError(f"unknown embedded engine {engine}")


def measure_engine(engine, source, raw, encoded, corpus, args, remove_self, measure_search):
    with tempfile.TemporaryDirectory(prefix=engine + "-", dir=args.work) as tmp:
        directory = Path(tmp)
        disk(directory)
        context = docker_engine(engine, cpu_string()) if engine in HTTP else nullcontext((None, None))
        with context as (client, storage):
            before = observe(args.temperature)
            start = time.perf_counter()
            if client:
                HTTP[engine][0](source, client)
            else:
                size = open_and_build(engine, directory, source, corpus, args)
            seconds = time.perf_counter() - start
            disk(directory)
            after = observe(args.temperature)
            if engine == "meilisearch":
                size = client.request("GET", "/stats")["usedDatabaseSize"]
            elif engine in ("elastic", "opensearch"):
                size = client.request("GET", "/corpus/_stats/store")["_all"]["primaries"]["store"]["size_in_bytes"]
            elif client:
                container, location = storage
                size = int(command("docker", "exec", container, "du", "-sk", location).split()[0]) * 1024
            if not measure_search:
                return dict(size=size, build_seconds=seconds, before=before, after=after)
            if engine in NATIVE:
                flags = ["--model", args.model] if engine in HYBRID else []
                if engine == SIMD_BRAIN:
                    flags.extend(["--prune-bm25", "--simd-scores"])
                elif engine == PRUNED_BRAIN:
                    flags.append("--prune-bm25")
                elif engine in SCORED_BRAIN:
                    flags.append("--scored-bm25")
                result = json.loads(command(args.field, "search", NATIVE[engine], directory, raw,
                                            args.temperature, "--remove-self",
                                            str(remove_self).lower(), *flags,
                                            "--cutoffs", *args.cutoffs))
            elif client:
                result = run_search(lambda text, k: HTTP[engine][1](client, text, k), encoded,
                                    args.cutoffs, remove_self, args.temperature)
            else:
                result = run_search(EMBEDDED[engine][1](directory), encoded, args.cutoffs,
                                    remove_self, args.temperature)
            return dict(size=size, build_seconds=seconds, before=before, after=after, result=result)


def cpu_string():
    return ",".join(map(str, sorted(os.sched_getaffinity(0))))


def normalize(rank, query, k, remove_self):
    return list(dict.fromkeys(str(doc) for doc in rank if not remove_self or str(doc) != query["id"]))[:k]


def quality(rankings, queries):
    ndcg, recall = [], []
    for rank, query in zip(rankings, queries, strict=True):
        relevant = query["rel"]
        gain = sum(relevant.get(doc, 0) / math.log2(i + 2)
                   for i, doc in enumerate(rank[:10]))
        ideal = sum(value / math.log2(i + 2)
                    for i, value in enumerate(sorted(relevant.values(), reverse=True)[:10]))
        ndcg.append(gain / ideal)
        recall.append(sum(doc in relevant for doc in rank[:100]) / len(relevant))
    return mean(ndcg), mean(recall)


def normalize_results(raw, queries, remove_self):
    return {
        (engine, result["k"]): [normalize(rank, query, result["k"], remove_self)
                                for rank, query in zip(result["rankings"], queries, strict=True)]
        for engine, data in raw.items() for result in data["result"]
    }

def agreement(left, right):
    pairs = list(zip(left, right, strict=True))
    exact = mean(a == b for a, b in pairs)
    overlap = mean(len(set(a) & set(b)) / max(len(a), len(b)) if a or b else 1
                   for a, b in pairs)
    return exact, overlap


def summarize(dataset, split, raw, queries, remove_self):
    normalized = normalize_results(raw, queries, remove_self)
    for engine, data in raw.items():
        base = dict(dataset=dataset, split=split, engine=engine, version=data["version"],
                    transport="loopback HTTP" if engine in HTTP else "in-process", cpus=data["cpus"],
                    queries=len(queries))
        builds = data.get("builds", [data])
        for i, build in enumerate(builds, 1):
            yield dict(base, run=f"build-{i}", index_bytes=build["size"],
                       build_seconds=build["build_seconds"], **telemetry(build))
        yield dict(base, run="build-median", index_bytes=median(b["size"] for b in builds),
                   build_seconds=median(b["build_seconds"] for b in builds))
        for result in data["result"]:
            k = result["k"]
            ranks = normalized[engine, k]
            ndcg10, recall100 = quality(ranks, queries)
            reference = normalized.get(("brain", k))
            metrics = dict(ndcg10=ndcg10, recall100=recall100 if k >= 100 else None)
            if reference is not None:
                metrics["exact_vs_brain"], metrics["overlap_vs_brain"] = agreement(ranks, reference)
            for n in (1, 8, 16):
                records = []
                for i, sample in enumerate((s for s in result["passes"] if s["clients"] == n), 1):
                    seconds = sample["seconds"]
                    timing = dict(seconds=seconds, qps=len(queries) / seconds)
                    if sample["milliseconds"]:
                        timing.update({f"p{p}_ms": percentile(sample["milliseconds"], p)
                                       for p in (50, 95, 99)})
                    yield dict(base, k=k, clients=n, run=i, **timing, **telemetry(sample))
                    records.append(timing)
                yield dict(base, k=k, clients=n, run="median", **metrics,
                           **{name: median(row[name] for row in records) for name in records[0]})


def telemetry(record):
    columns = {}
    for key in ("before", "after"):
        values = record[key]
        columns.update({f"load{period}_{key}": load
                        for period, load in zip((1, 5, 15), values["load"])})
        columns[f"cpu_c_{key}"] = values["temp_c"]
    return columns


def version(engine, args):
    if engine in NATIVE:
        return args.brain_version
    if engine in HTTP:
        from field_engines import SERVERS
        return SERVERS[engine][0].split(":")[-1]
    if engine == "sqlite":
        return sqlite3.sqlite_version
    if engine == "lucene":
        return Path(os.environ["BENCH_ANSERINI_JAR"]).stem.removesuffix("-fatjar")
    if engine == "pisa":
        return importlib.metadata.version("pyterrier-pisa")
    module = importlib.import_module(EMBEDDED[engine][2])
    return module.__version__


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--field", type=Path, required=True)
    parser.add_argument("--evaluate", type=Path, required=True)
    parser.add_argument("--temperature", type=Path, required=True)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--graph", type=Path)
    parser.add_argument("--msmarco", type=Path)
    parser.add_argument("--passages", type=int, choices=[MSMARCO_FULL, 2_000_000], default=MSMARCO_FULL)
    parser.add_argument("--brain-version", default="working tree")
    parser.add_argument("--split", choices=["test", "calibration"], default="test")
    parser.add_argument("--cutoffs", type=int, nargs="+", default=[10, 100])
    parser.add_argument("--continue-on-error", action="store_true")
    parser.add_argument("--build-runs", type=int, choices=[1, 3], default=3)
    parser.add_argument("--engines", nargs="+", choices=[*NATIVE, *EMBEDDED, *HTTP], required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.work = args.work.resolve()
    args.work.mkdir(parents=True, exist_ok=True)
    if args.msmarco and (HYBRID.intersection(args.engines) or args.split != "test"):
        parser.error("MS MARCO supports lexical test runs")
    # Shared-host jobs have assigned, disjoint CPU lanes. Quiet runs use one host lock.
    lane = f"-{cpu_string()}" if shared_host() else ""
    lockpath = Path(tempfile.gettempdir()) / f"brain-retrieval-benchmark{lane}.lock"
    with lockpath.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        dataset, corpus, queries, remove_self = (
            msmarco(args) if args.msmarco else quora(args.data, args.work, args.split)
        )
        source, raw, encoded = encode_inputs(
            args, corpus, queries, native_only=all(engine in NATIVE for engine in args.engines),
        )
        if args.msmarco and not any(engine in NATIVE for engine in args.engines):
            corpus.unlink(missing_ok=True)
        output = args.output
        output.mkdir(parents=True, exist_ok=True)
        for engine in args.engines:
            target = output / f"{engine}.json"

            def save_run(result):
                pending = target.with_suffix(".tmp")
                pending.write_text(json.dumps(result), encoding="utf-8")
                pending.replace(target)

            try:
                engine_version = version(engine, args)
                if target.exists():
                    result = json.loads(target.read_text(encoding="utf-8"))
                    if (result["version"], result["cpus"]) != (engine_version, cpu_string()):
                        raise ValueError(f"Existing {engine} results use a different build or lane")
                    if (result.get("dataset", dataset), result.get("split", args.split)) != (dataset, args.split):
                        raise ValueError(f"Existing {engine} results use a different dataset or split")
                    if [row["k"] for row in result["result"]] != args.cutoffs:
                        raise ValueError(f"Existing {engine} results use different cutoffs")
                    result.setdefault("builds", [
                        {name: result[name] for name in ("size", "build_seconds", "before", "after")}
                    ])
                else:
                    wait_for_load()
                    print(f"{dataset} | {args.split} | {engine}", flush=True)
                    result = measure_engine(engine, source, raw, encoded, corpus, args, remove_self, True)
                    first = {name: result[name] for name in ("size", "build_seconds", "before", "after")}
                    result.update(dataset=dataset, split=args.split, version=engine_version,
                                  cpus=cpu_string(), builds=[first])
                    save_run(result)
                while len(result["builds"]) < args.build_runs:
                    wait_for_load()
                    build = measure_engine(engine, source, raw, encoded, corpus, args, remove_self, False)
                    result["builds"].append(build)
                    save_run(result)
            except Exception as error:
                if not args.continue_on_error:
                    raise
                print(f"{engine} failed: {error}", flush=True)
                disk(args.work)
        measured = {path.stem: json.loads(path.read_text(encoding="utf-8"))
                    for path in sorted(output.glob("*.json"))}
        with (output / "results.csv").open("w", newline="", encoding="utf-8") as out:
            writer = csv.DictWriter(out, fieldnames=FIELDS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(summarize(dataset, args.split, measured, queries, remove_self))
        ranked = normalize_results(measured, queries, remove_self)
        with (output / "agreement.csv").open("w", newline="", encoding="utf-8") as out:
            writer = csv.writer(out, lineterminator="\n")
            writer.writerow(("dataset", "k", "engine_a", "engine_b", "queries", "exact", "overlap"))
            for k in args.cutoffs:
                for a, b in combinations(sorted(measured), 2):
                    if (a, k) in ranked and (b, k) in ranked:
                        writer.writerow((dataset, k, a, b, len(queries),
                                         *agreement(ranked[a, k], ranked[b, k])))


if __name__ == "__main__":
    main()
