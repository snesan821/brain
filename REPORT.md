# Brain retrieval benchmark

## Custom BM25 prototype

The prototype uses memory-mapped document windows and precomputed BM25 contributions, with a bitmap and score bound for each nonempty term window. It traverses the cheapest required posting list when the score bounds prove a term must match. A reference replay handles rankings that could change when floating-point addition is reordered. The implementation uses Brain's own posting format and executor. [Ding and Suel, SIGIR 2011](https://doi.org/10.1145/2009916.2010048) · [Mallia et al., WSDM 2021](https://doi.org/10.1145/3437963.3441813) · [PISA workshop paper, July 25, 2019](https://research.engineering.nyu.edu/~suel/papers/pisa-ossirc19.pdf)

An initial paired run used one snapshot on the Intel Core i7-11800H and compared warm top-10 retrieval on the pinned 1,000-query Quora test split. All three Brain modes returned 1,000 identical ordered top tens. The custom path is available in the benchmark example.

| Mode | Reference p50 / p95 (ms) | Custom p50 / p95 (ms) | NDCG@10 |
| --- | ---: | ---: | ---: |
| Plain BM25 | 0.488 / 2.238 | 0.592 / 2.439 | 0.803577 |
| Keyword | 0.615 / 2.608 | 0.845 / 3.248 | 0.801589 |
| Hybrid | 1.004 / 3.099 | 1.352 / 4.025 | 0.832125 |

## Public claim

On the 522,931-passage BEIR Quora corpus with 1,000 held-out queries on an Intel Core i7-11800H, Brain plain BM25 returned warm top-10 results at 0.405 ms p50 and 0.803577 NDCG@10, compared with PISA, the fastest measured rival at 0.219 ms p50 and 0.804363 NDCG@10.

## BEIR Quora

Measured December 8, 2026. The seed-42 cohort uses pinned query IDs, order, texts, and judgments. The runner retrieves an extra result, removes the query passage itself, and scores the first ten distinct passages. Each engine gets a warm-up pass and three timing passes for each client count. The table uses the median pass percentile for one serial client and the median throughput across the 16-client passes. CPUs 3, 4, 11, and 12 share two physical cores. Latency includes retrieval through document IDs. The serialized CLI and citation lookups are measured separately. [Split ledger](SPLITS.md)

Brain runs its analyzer in process. The configurable rivals take pre-analyzed tokens with a lossless token-ID mapping. Each engine uses its own BM25 formula, tie-breaking and ranking implementation. The sampled CPU package temperatures ranged from 85 to 100 °C. Five-minute load at timing-pass start ranged from 3.87 to 4.41. [Raw passes and build samples](bench/field-quora-refresh.csv) · [1080 × 1350 latency chart](bench/quora-1080x1350.png)

| Engine / mode | p50 (ms) | p95 (ms) | QPS@16 | NDCG@10 |
| --- | ---: | ---: | ---: | ---: |
| PISA | 0.218573 | 0.923947 | 3,356 | 0.804363 |
| Brain plain BM25 | 0.404677 | 1.858043 | 4,036 | 0.803577 |
| Brain keyword | 0.522970 | 2.210896 | 3,273 | 0.801589 |
| bm25s | 0.580593 | 0.782202 | 3,309 | 0.802948 |
| Lucene / Anserini | 0.604820 | 1.345553 | 3,529 | 0.804039 |
| Brain hybrid | 0.845267 | 2.668270 | 2,362 | 0.832125 |
| Tantivy | 1.551883 | 2.287653 | 1,409 | 0.805363 |

| Brain mode | p50 rank | p95 rank | QPS@16 rank | NDCG@10 rank |
| --- | ---: | ---: | ---: | ---: |
| Brain plain BM25 | 2/7 | 4/7 | 1/7 | 5/7 |
| Brain keyword | 3/7 | 5/7 | 5/7 | 7/7 |
| Brain hybrid | 6/7 | 7/7 | 6/7 | 1/7 |

Brain plain BM25 missed the 0.239 ms p50 and 1.017 ms p95 targets. PISA led the p50 comparison and bm25s had the lowest p95.

### Before and after

The reference is revision `dd6c3ed`. The measured release build is revision `4e1ff82`. The historical field survey and the earlier timing protocol are available with `git show dd6c3ed:REPORT.md`.

| Engine / mode | p50 (ms) before → after | p95 (ms) before → after | QPS@16 before → after | NDCG@10 before → after |
| --- | ---: | ---: | ---: | ---: |
| PISA | 0.239093 → 0.218573 | 1.017462 → 0.923947 | 3,218 → 3,356 | 0.804363 → 0.804363 |
| Brain plain BM25 | 0.460626 → 0.404677 | 2.045062 → 1.858043 | 3,535 → 4,036 | 0.803577 → 0.803577 |
| Brain keyword | 0.573245 → 0.522970 | 2.296218 → 2.210896 | 2,994 → 3,273 | 0.801589 → 0.801589 |
| Brain hybrid | 0.904932 → 0.845267 | 2.854187 → 2.668270 | 2,213 → 2,362 | 0.832125 → 0.832125 |

Plain BM25 p50 fell 12.1%, keyword p50 fell 8.8%, and hybrid p50 fell 6.6% from the prior benchmark. In an additional paired run using the same Quora index and harness, the mapped rerank and full LTO build reduced keyword p50 from 0.577 ms to 0.515 ms. Ranking and quality held across all three Brain modes. The checker applied the same self-match removal and ordered top-ten comparison against the separately executed `dd6c3ed` binary on all 1,000 queries. [Prior field runs](bench/field-quora-results.csv) · [Exact rankings and NDCG evidence](bench/quora-exact.json)

## Rust CLI default

`brain index` prepares the embedded snapshot. Ordinary Rust `brain find` uses the keyword path with BM25 and the existing ordered-bigram boost. `brain find --legacy-fts5` runs SQLite FTS5 explicitly. Databases without a current embedded snapshot use SQLite FTS5 until the next Rust indexing run. `find --fast` requires a current snapshot. The Python installation defaults to SQLite FTS5.

The earlier Brain FTS5 Quora benchmark recorded 22.1 ms in-process p50 and 0.639 NDCG@10. The current embedded keyword run recorded 0.523 ms p50 and 0.801589 NDCG@10 on the pinned Quora cohort, approximately 0.163 higher NDCG. The old FTS5 timing came from an earlier protocol. A separate current end-to-end comparison ran 20 warm-filesystem process launches per mode, returning ten JSON citations for `greenhouse irrigation` from 100,000 synthetic notes and 500,000 passages. Embedded was 2.35 ms p50 and 2.42 ms p90. The explicit FTS5 route was 17.25 ms p50 and 17.74 ms p90. A compatibility check also verified FTS5 JSON byte-for-byte against the reference binary. [Earlier Quora FTS5 evidence](bench/RESULTS-speed-1.md) · [Synthetic notes benchmark](benchmarks/bench_rust.py)

## Keyword profile

The stage timers cover 512 separate Quora calibration queries with a requested limit of 11. Hardware performance counters were inaccessible on the host. The stage timings include instrumentation overhead, and the package temperatures differed between runs. [Stage timing samples](bench/field-profile-refresh.csv)

| Stage | Before, total ms | After, total ms |
| --- | ---: | ---: |
| BM25 | 378.106 | 363.247 |
| Fetch rerank tokens | 18.146 | 1.670 |
| Evaluate bigram coverage | 3.107 | 4.288 |
| Query analysis | 2.250 | 2.197 |
| IDs and sorting | 1.700 | 1.568 |

The new immutable segment files use fixed offsets into concatenated token bytes. A candidate reads its existing analyzed tokens directly, avoiding the bytes-column dictionary decode. The scorer uses the existing bigrams and stops scanning once every query bigram has matched. Existing indexes can read the original bytes column or fall back to stored passages. Reindexing upgrades an older snapshot and keeps its current vector graph. The Quora keyword footprint increased from 49.79 MiB to 76.41 MiB. The release build also uses full link-time optimization with one codegen unit.

BM25 still accounts for 97.4% of the measured keyword time. Tantivy 0.25's Block-Max WAND performs BM25 traversal. The best document-window prototype measured 0.391 ms p50 and 2.032 ms p95 in a paired run against 0.395 ms and 1.790 ms for the reference. The eager-postings and Block-Max MaxScore trials also preserved the checked rankings and spent more time at p95. [Pinned Tantivy WAND source, August 20, 2025](https://github.com/quickwit-oss/tantivy/blob/b4139bc3536ac7217995633cbd469a4bf2a23fc3/src/query/boolean_query/block_wand.rs) · [Ding and Suel, SIGIR 2011](https://doi.org/10.1145/2009916.2010048) · [Dimopoulos, Nepomnyachiy and Suel, WSDM 2013](https://research.engineering.nyu.edu/~suel/papers/bmm.pdf) · [Dimopoulos, Nepomnyachiy and Suel, SIGIR 2013](https://research.engineering.nyu.edu/~suel/papers/filter.pdf) · [Mallia, Suel and Tonellotto, SIGIR 2024](https://arxiv.org/abs/2405.01117) · [PISA Block-Max MaxScore reference, June 25, 2025](https://github.com/pisa-engine/pisa/blob/836c0d9a231acd38cc5d044b60a30ac52a9551bc/include/pisa/query/algorithm/block_max_maxscore_query.hpp)

## Full BEIR MS MARCO

The passage benchmark streamed the full 8,841,823 documents from the original archive and used all 43 positive-judgment queries in the official graded test split. It used the same warm top-10 timing protocol and CPU lane with one index build per engine. Brain's build reads the archive directly and stores passage text and rerank tokens. The rival indexes use a shared token export and store passage IDs. [Raw passes](bench/field-msmarco-refresh.csv) · [Prior full-corpus runs](bench/field-msmarco-results.csv)

| Engine / mode | p50 (ms) | p95 (ms) | QPS@16 | NDCG@10 | Build (s) | Index (MiB) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| PISA | 0.929849 | 6.225368 | 543 | 0.476808 | 176.0 | 4,304.7 |
| Brain keyword | 2.268427 | 13.939709 | 463 | 0.483833 | 231.0 | 6,052.1 |
| Tantivy | 6.654574 | 17.391379 | 254 | 0.475836 | 58.6 | 494.2 |

## Coverage

The seven Quora rows establish results for the tested configurations, corpus and machine. Typesense, SQLite FTS5, DuckDB FTS, Vespa and rival hybrid configurations have no complete row in this rerun. Infino, LanceDB, Qdrant, SeekStorm, OpenSearch, Meilisearch and Elasticsearch have prior measurements. Seismic is an approximate sparse retrieval method. The hybrid row uses the pinned Potion checkpoint and a graph rebuilt from the original Quora vector snapshot. The reference and candidate used the same rebuilt graph. [Historical field runs](bench/field-quora-results.csv) · [Seismic paper, April 29, 2024](https://arxiv.org/abs/2404.18812) · [Pinned Potion checkpoint, March 27, 2026](https://huggingface.co/minishlab/potion-base-8M/commit/bf8b056651a2c21b8d2565580b8569da283cab23)

## Reproduce

Use Linux, Cargo, the [pinned benchmark Python packages](bench/field-requirements.txt), and the original [BEIR Quora archive](https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/quora.zip) and [BEIR MS MARCO passage archive](https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/msmarco.zip). Extract Quora under `DATA/quora`. The runner regenerates the seed-42 query input if `DATA/q1000.json` is absent and validates the split and corpus digests. The MS MARCO archive SHA-256 is `f46aed8343564261c27228b7cf22dde5c9a70143fe34dc3c589bd5322308712a`.

Set `JAVA_HOME` to the JDK 21 installation and `BENCH_ANSERINI_JAR` to the Anserini 2.4.0 fat JAR. Set `MODEL` to the pinned Potion files and `GRAPH` to the vector graph produced by `bench/quora.py prepare` from the original vector snapshot and SQLite chunk map. The graph in this run had SHA-256 `708c77b5fbba2cc5c9a1d6c2bb398d12b7c36defb36061192728d0c2a773da28`. Set `SENSOR` to the CPU package's Linux temperature input.

```sh
cargo build --manifest-path rust/Cargo.toml --locked --release --example field --example evaluate
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 NUMBA_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
export IR_DATASETS_HOME="$WORK/ir-datasets"

taskset -c 3,4,11,12 python3 bench/field.py \
  --data "$DATA" --work "$WORK/quora" --output "$OUTPUT" \
  --field rust/target/release/examples/field --evaluate rust/target/release/examples/evaluate \
  --temperature "$SENSOR" --cutoffs 10 --model "$MODEL" --graph "$GRAPH" \
  --brain-version "$(git rev-parse --short HEAD)" \
  --engines pisa brain-bm25 brain brain-hybrid lucene tantivy bm25s

python3 bench/check_exact.py "$WORK/quora/quora-input" "$REFERENCE_OUTPUT" "$OUTPUT" \
  --engines brain-bm25 brain brain-hybrid
python3 bench/field_chart.py "$OUTPUT/results.csv" bench/quora-1080x1350.png
```

Use the same command with the `dd6c3ed` example binaries and a separate output directory for the reference. If `DATA/q1000.json` already exists, pass `DATA` to the exactness checker. Pass `--msmarco "$MSMARCO"` and a new work and output directory to run the full passage workload. Choose `--engines brain tantivy pisa` and omit the model flags for that run. The runner records per-query samples and rankings outside Git. The committed CSV files contain pass and build summaries.

## Verification

Rust tests and all-target Clippy with warnings denied passed. All 33 Python tests passed, including the public file scanner. On both the bundled notes and the generated 10,000-note corpus, all 40 queries returned the same ordered JSON through the default Rust route and explicit `--fast`. The same 40 cases in each corpus matched Python when both CLIs used FTS5. The legacy flag, stale snapshot fallback, graph-preserving upgrade, and mapped-token fallback all passed. The PNG is 1080 × 1350 and all three Brain NDCG@10 values match the reference to six decimals. Gitleaks reported zero findings.

The lowest recorded free space was 57,940,598,784 bytes (54.0 GiB). The disk guard never triggered, and the run reused the existing MS MARCO archive. The Quora archive, model files, JDK, Anserini JAR, and Python dependency downloads totaled under 3 GiB. Benchmark outputs were committed locally.
