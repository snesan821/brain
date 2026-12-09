# Brain retrieval benchmark

## Public claim

On the 522,931-passage BEIR Quora corpus with 1,000 held-out queries on an Intel Core i7-11800H, Brain scored BM25 returned warm, single-threaded top-10 results at 0.376 ms p50 and 0.803577 NDCG@10, and PISA was the fastest measured rival at 0.234 ms p50 and 0.804363 NDCG@10.

## BEIR Quora

Measured December 8, 2026. The seed-42 held-out cohort fixes query IDs, order, texts, and judgments. The runner retrieves an extra result to allow for removal of the query passage, then keeps the first ten distinct passages. Each engine receives a warm-up pass and three passes at each client count. Latency is the median of the three one-client pass percentiles and includes retrieval through document IDs. QPS@16 is the median throughput of the 16-client passes. CPUs 2, 5, 10, and 13 cover two physical cores and their SMT siblings. Five-minute load at timing-pass start ranged from 1.36 to 1.85, and package temperatures ranged from 94 to 100 °C. [Split ledger](SPLITS.md) · [Raw pass summaries](bench/field-quora-scored.csv) · [1080 × 1350 latency chart](bench/quora-1080x1350.png)

Brain runs its analyzer in process. The configurable rivals take pre-analyzed terms through a lossless token-ID mapping. Each rival uses its own BM25 scoring and tie-breaking rules. The Brain rows in this comparison use the scored postings index.

| Engine / mode | p50 (ms) | p95 (ms) | QPS@16 | NDCG@10 |
| --- | ---: | ---: | ---: | ---: |
| PISA | 0.233610 | 0.960564 | 3,010 | 0.804363 |
| Brain plain BM25 | 0.375530 | 1.646451 | 4,947 | 0.803577 |
| Brain keyword | 0.488848 | 1.987855 | 3,987 | 0.801589 |
| bm25s | 0.588877 | 0.795222 | 3,361 | 0.802948 |
| Lucene / Anserini | 0.596028 | 1.292064 | 3,238 | 0.804039 |
| Brain hybrid | 0.823390 | 2.449851 | 2,731 | 0.832125 |
| Tantivy | 1.570569 | 2.332266 | 1,425 | 0.805363 |

| Brain mode | p50 rank | p95 rank | QPS@16 rank | NDCG@10 rank |
| --- | ---: | ---: | ---: | ---: |
| Plain BM25 | 2/7 | 4/7 | 1/7 | 5/7 |
| Keyword | 3/7 | 5/7 | 2/7 | 7/7 |
| Hybrid | 6/7 | 7/7 | 6/7 | 1/7 |

### Before and after

The same-session comparison used revision `ac0c83c` with scored postings disabled or enabled. A separate paired run used the same snapshot and ran the original `012b581` binary against the scored build. NDCG@10 and all 1,000 ordered top tens matched in every mode in both comparisons. The older timing series and its method are in `git show 012b581:REPORT.md`. [Parity fingerprints](bench/quora-exact.json) · [Paired measurements](bench/scored-verification.json)

| Mode | Historical p50 / p95 (ms) | Same-session reference (ms) | Scored (ms) | Reference → scored QPS@16 |
| --- | ---: | ---: | ---: | ---: |
| Plain BM25 | 0.404677 / 1.858043 | 0.401595 / 1.854019 | 0.375530 / 1.646451 | 3,919 → 4,947 |
| Keyword | 0.522970 / 2.210896 | 0.518634 / 2.216100 | 0.488848 / 1.987855 | 3,162 → 3,987 |
| Hybrid | 0.845267 / 2.668270 | 0.837439 / 2.611705 | 0.823390 / 2.449851 | 2,331 → 2,731 |
| PISA | 0.218573 / 0.923947 | 0.233610 / 0.960564 | — | — |

The scored index cut plain BM25 p50 by 6.5% and p95 by 11.2% in the full table. Keyword p50 fell 5.7% and p95 fell 10.3%. PISA led p50 on both corpora and bm25s led Quora p95. Brain exposes scored postings through `--scored-bm25` on Rust `index` and `find`.

The hybrid graph was rebuilt from the original Quora vectors. Both binaries read that same graph, with SHA-256 `f995184ad984ff8c24b34f4de91f241ff7d54c406d65b6fbb9c9b4025e9cdbf1`. Its byte hash and hybrid ranking fingerprint differ from the earlier graph run. Its NDCG@10 still rounds to 0.832125, and switching the lexical executor on this graph preserved every ordered top ten.

## Scored postings

Each scored Tantivy segment gets a versioned Brain query file. The builder reads the segment's term dictionary and postings, uses corpus-wide document frequencies and average length, and stores each exact `f32` BM25 contribution. The file keeps the term directory, per-block upper scores, sorted document IDs, and scores in separate contiguous sections. Dictionary lookups verify the token bytes after matching the hash. Query-time search seeks directly into the mapped document IDs and reads scores after block-level pruning. Tantivy supplies build-time postings and retains passage storage and ID columns.

Brain's Rust executor handles scored traversal and keeps a compact, document-ordered set of active cursors. It uses the largest term upper bound to choose which list to advance when a block cannot reach the cutoff. It seeks through the block directory and batches documents where a single cursor can contribute. It preserves the reference's cursor ordering, floating-point accumulation and cutoff updates, including the buffered union order when a query term is absent from a segment. Segment ordinal and document ID break score ties. After query analysis and scratch preparation, traversal and selection allocate zero heap bytes. A counting-allocator test checks the single-term, multi-term and absent-term cases. [Broder et al., CIKM 2003](https://doi.org/10.1145/956863.956944) · [Ding and Suel, SIGIR 2011](https://doi.org/10.1145/2009916.2010048) · [PISA workshop paper, July 25, 2019](https://research.engineering.nyu.edu/~suel/papers/pisa-ossirc19.pdf) · [PISA retrieval guide, accessed December 8, 2026](https://pisa-engine.github.io/pisa/book/guide/algorithms.html) · [Pinned Tantivy 0.25 traversal](https://github.com/quickwit-oss/tantivy/blob/b4139bc3536ac7217995633cbd469a4bf2a23fc3/src/query/boolean_query/block_wand.rs) · [Pinned Tantivy collector](https://github.com/quickwit-oss/tantivy/blob/b4139bc3536ac7217995633cbd469a4bf2a23fc3/src/collector/top_score_collector.rs) · [Pinned Tantivy buffered union](https://github.com/quickwit-oss/tantivy/blob/b4139bc3536ac7217995633cbd469a4bf2a23fc3/src/query/union/buffered_union.rs)

The Quora keyword snapshot rose from 76.41 MiB to 111.75 MiB, adding 35.33 MiB or 46.24%. The earlier compact snapshot was 49.79 MiB. Building the scored posting file into the existing Quora snapshot took 0.06 seconds in a separate build measurement. Total snapshot sizes include the existing rerank and passage files.

### Traversal experiments

The document-window prototype accumulated scores over 64-document bitmaps, using MaxScore bounds to eliminate windows and candidates. It achieved exact parity for all 1,000 held-out queries and measured 0.592 ms p50 and 2.439 ms p95 for plain BM25 in its paired run. A second level of bounds and exact rounding ranges reduced some work. At a keyword pool of 24, 386 of 512 calibration queries still needed a reference replay to resolve BM25 ordering, and another 77 needed a replay after phrase scoring. The scored-posting executor preserves the reference arithmetic directly. [Turtle and Flood, November 1995](https://doi.org/10.1016/0306-4573(95)00020-H) · [Mallia et al., WSDM 2021](https://doi.org/10.1145/3437963.3441813)

On the 512-query calibration split, the batched scalar seek measured 0.346 ms p50 and 1.632 ms p95 for plain BM25, compared with 0.365 ms and 1.791 ms using AVX2 seeks. In a separate calibration pass, keeping active heads and current bounds contiguous reduced the batched scalar result from 0.344 / 1.687 ms to 0.328 / 1.584 ms. All variants in these timing comparisons preserved the calibration rankings.

Stage instrumentation across 512 calibration queries at a requested limit of 11 measured 379.59 ms in reference BM25 and 344.47 ms in scored BM25. The remaining stages totaled 9.45 and 10.99 ms respectively. The reference and scored package temperatures were 100 and 94 °C, and the totals include instrumentation.

## Full BEIR MS MARCO

The scale benchmark used all 8,841,823 passages and the 43 positive-judgment queries in the official BEIR test split. The reference and scored Brain binaries shared a snapshot. PISA and Tantivy were rebuilt and measured on the same CPU lane in the same session. Both scored Brain modes preserved 43/43 ordered top tens. [Scale pass summaries](bench/field-msmarco-scored.csv) · [Parity fingerprints](bench/scored-verification.json)

| Engine / mode | p50 (ms) | p95 (ms) | NDCG@10 |
| --- | ---: | ---: | ---: |
| PISA | 0.945656 | 6.415931 | 0.476808 |
| Brain plain BM25 reference | 1.674319 | 10.797843 | 0.475890 |
| Brain scored BM25 | 1.704878 | 11.119346 | 0.475890 |
| Brain keyword reference | 2.157191 | 13.037136 | 0.483833 |
| Brain scored keyword | 2.014678 | 12.156397 | 0.483833 |
| Tantivy | 6.978166 | 18.033475 | 0.475836 |

MS MARCO scored keyword improved 6.6% on the paired reference p50. PISA led both Brain modes and the earlier PISA p50 was 0.930 ms. The scored sidecar took 12.61 seconds to build and added 2.22 GiB to the existing scale snapshot. The lowest sampled free space was 53.28 GB (49.62 GiB), above the 15 GiB reserve. Both corpora and the model files were reused locally.

## Rust CLI and verification

Twenty warm-filesystem process launches per mode returned ten JSON citations for the same synthetic query over 100,000 notes and 500,000 passages. Run order rotated across modes. The scored route returned byte-identical JSON to the default and reference Rust binaries. The explicit FTS5 route returned byte-identical JSON to the reference binary's FTS5 route. [Process timing samples](bench/scored-verification.json) · [Synthetic note generator](benchmarks/bench.py)

| CLI route | p50 (ms) | p90 (ms) |
| --- | ---: | ---: |
| Reference default | 2.041 | 2.195 |
| Current default | 1.856 | 1.915 |
| Scored BM25 | 1.798 | 1.883 |
| Explicit SQLite FTS5 | 16.715 | 17.374 |

The default remained under the earlier 2.35 ms p50. Upgrading an existing hybrid snapshot to scored postings preserved its vector graph byte-for-byte and returned identical hybrid JSON on the bundled notes. Rust tests passed, including 40/40 exact JSON comparisons per corpus on the bundled notes and the generated 10,000-note corpus. The comparisons cover scored, default, explicit embedded, and Rust/Python FTS5 behavior. Clippy with warnings denied and all 33 Python tests passed. Gitleaks found zero leaks and the public-file privacy check passed.

## Reproduce

Use Linux, the [pinned benchmark dependencies](bench/field-requirements.txt), the original [BEIR Quora archive](https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/quora.zip), and the [BEIR MS MARCO archive](https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/msmarco.zip). Extract Quora under `DATA/quora`. Set `JAVA_HOME` to a JDK 21 installation, `BENCH_ANSERINI_JAR` to the Anserini 2.4.0 fat JAR, and `SENSOR` to the package temperature input. Point `MODEL` at the pinned Potion files and `GRAPH` at the graph produced with `bench/quora.py prepare` and the original Quora vector snapshot. The MS MARCO archive SHA-256 is `f46aed8343564261c27228b7cf22dde5c9a70143fe34dc3c589bd5322308712a`. [Pinned Potion checkpoint, March 27, 2026](https://huggingface.co/minishlab/potion-base-8M/commit/bf8b056651a2c21b8d2565580b8569da283cab23)

```sh
cargo build --manifest-path rust/Cargo.toml --locked --release --example field --example evaluate
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 NUMBA_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
export IR_DATASETS_HOME="$WORK/ir-datasets"

taskset -c 2,5,10,13 python3 bench/field.py \
  --data "$DATA" --work "$WORK/quora" --output "$OUTPUT" \
  --field rust/target/release/examples/field --evaluate rust/target/release/examples/evaluate \
  --temperature "$SENSOR" --cutoffs 10 --build-runs 1 --model "$MODEL" --graph "$GRAPH" \
  --brain-version "$(git rev-parse --short HEAD)" \
  --engines pisa brain-bm25 brain-bm25-scored brain brain-scored brain-hybrid brain-hybrid-scored bm25s lucene tantivy

python3 bench/check_exact.py "$DATA" "$OUTPUT" "$OUTPUT" \
  --engines brain-bm25 brain brain-hybrid --candidate-suffix=-scored
python3 bench/field_chart.py "$OUTPUT/results.csv" bench/quora-1080x1350.png
```

If the runner generated the held-out query input, pass `"$WORK/quora/quora-input"` as the first argument to the exactness checker. To pair timings on a single snapshot, run `field build-scored INDEX` and invoke `field search` on that index with the same queries and cutoff, once with each backend. For the scale benchmark, pass `--msmarco "$MSMARCO"`, use new work and output directories, omit the model and graph flags, and select `pisa brain brain-scored tantivy`. Allow disk headroom for the builds and the token export.

The comparison covers the pinned engine configurations and this protocol. Venturini's recent abc index measures exact retrieval over learned sparse encoders on MS MARCO, a different scoring workload. [Venturini, November 21, 2026](https://arxiv.org/abs/2611.28555)
