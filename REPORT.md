# Brain retrieval benchmark

On the 522,931-passage BEIR Quora corpus and one Intel Core i7-11800H, PISA answered warm in-process top-10 queries in 0.239093 ms p50 at 0.804363 NDCG@10, versus Brain keyword at 0.573245 ms p50 and 0.801589 NDCG@10. Results from the previous benchmark are available with the [frozen configuration and prior measurements](bench/RESULTS-speed-1.md).

## Published field

These excerpts describe the source's workload. Hardware, ranking, caching, transport, and scoring vary across sources. The page dates are the publication or benchmark dates stated by the source. All pages were accessed **December 8, 2026**.

| Engine | Retrieval | Published benchmark excerpt | Source date and context |
| --- | --- | --- | --- |
| Elasticsearch 9.x | Lucene BM25, hybrid | “Elasticsearch 9.5.7 … 6.4 … 9.8 … 13.3” | Nov 28–29, 2026. Client p50/p90/p99 ms at 8 QPS, 10M passages, caches off, local disk. [Kosha's benchmark](https://getkosha.dev/benchmarks/) and [Elastic nightly benchmarks](https://elasticsearch-benchmarks.elastic.co/) |
| OpenSearch | Lucene BM25, hybrid | “query latencies have decreased on average ~11× compared to OpenSearch 1.3” | Dec 8, 2025. Standard Big5 workload for OpenSearch 3.3. The Nov 28–29, 2026 Kosha run shows 6.6 ms p50 with caches off. [OpenSearch](https://opensearch.org/blog/opensearch-3-3-performance-innovations-for-ai-search-solutions/) · [Kosha benchmark](https://getkosha.dev/benchmarks/) |
| Lucene / Anserini | BM25, hybrid via Anserini | “BM25 … 0.22 … 128 … 0.39 … 0.64” | Nov 2026. Table 4 lists build hours, index GB, and median/p90 seconds for 50 topics, including document fetch. [InfiniSearch paper](https://borowiecki.dev/pdf/2611.36106#page=7) · [Anserini benchmark paper, July 2026](https://cs.uwaterloo.ca/~jimmylin/publications/Sharifymoghaddam_etal_SIGIR2026.pdf) |
| Tantivy | BM25 | “Tantivy is approximately 2x faster than Lucene” | Undated repository text. Benchmark mix matters. PISA's July 2025 presentation lists Tantivy 0.22 at 1,900 µs p50 for top-1,000 unions. [Tantivy](https://github.com/quickwit-oss/tantivy/?rev=924fc70) · [PISA slides](https://pisa-engine.github.io/static/SIGIR2025-2.pdf#page=19) |
| PISA | BM25, sparse | “PISA … 0.76 … 1.06 … 1.57 … 0.266” | 2026 proceedings, Table 3. Lexical p50/p90/p99 in ms and nDCG@10. [Fröbe et al.](https://downloads.webis.de/publications/papers/froebe_2026a.pdf#page=10) |
| SeekStorm | BM25F, hybrid | “2.0x-9.5x lower in average latency and 3.1x-17.0x lower at P99 than the better of Lucene and Tantivy” | Undated benchmark page, listing SeekStorm 1.0.0. 5M Wikipedia documents, top-k plus count. The project posted v5.3.0 Nov 28, 2026. [Benchmark](https://github.com/SeekStorm/SeekStorm#benchmarks) · [Release](https://github.com/SeekStorm/SeekStorm/releases/tag/v5.3.0) |
| bm25s | Eager sparse BM25 | “quora … 1892.98 … 308.58 … 43.02” | Undated benchmark repository. Four-thread QPS for PISA, BM25S, and Elasticsearch, respectively. [Authors' benchmark](https://github.com/xhluca/bm25-benchmarks/) |
| Meilisearch | Typo-tolerant lexical, hybrid | “Meilisearch returns search results in under 50 milliseconds for typical workloads.” | Undated product claim. Workload and percentile are unspecified. The lexical ranking uses bucket sort. [Full-text performance](https://www.meilisearch.com/products/fulltext-search) · [Ranking article](https://www.meilisearch.com/blog/how-full-text-search-engines-work) |
| Typesense | Heuristic lexical, hybrid | “104 concurrent search queries per second, with an average search processing time of 11ms.” | Undated benchmark. 2.2M recipes on four vCPUs. [Benchmark](https://typesense.org/docs/overview/benchmarks.html) · [Ranking](https://typesense.org/docs/guide/ranking-and-relevance.html) |
| Vespa | WAND/BM25, hybrid | “about 15 ms when used as a single stage retriever fetching 10 hits.” | 2021. Single-threaded client, 8.8M MS MARCO passages. [Vespa MS MARCO study](https://blog.vespa.ai/pretrained-transformer-language-models-for-search-part-2/) |
| Qdrant | Sparse BM25 vectors, dense, fusion | “Fusion beat the better single retriever on four of five datasets.” | Undated guide. One local container, one request at a time, 200 candidates per prefetch. [Qdrant hybrid benchmark](https://qdrant.tech/documentation/search-tuning/how-to-tune-hybrid-search/) |
| LanceDB | Native inverted FTS, hybrid | “P99 latencies under 50ms on 40M-row tables” | June 2025. The Nov 2026 enterprise article also reports 15–28 ms median FTS latency during live writes, a different workload. [June benchmark](https://www.lancedb.com/blog/newsletter-june-2025) · [Nov benchmark](https://www.lancedb.com/blog/lancedb-real-time-engine) |
| DuckDB FTS | SQL extension BM25 | “DuckDB … 6.75 … 8.34 … 8.51 … 0.266” | 2026 proceedings, Table 3. Lexical p50/p90/p99 in ms and nDCG@10. [Fröbe et al.](https://downloads.webis.de/publications/papers/froebe_2026a.pdf#page=10) |
| SQLite FTS5 | Embedded BM25 | “pure FTS5 BM25 median latency is `23.265 ms`” | Undated benchmark from its author. 5,000 synthetic records, top 20, with snippets and dense template matches. [Benchmark source](https://github.com/victormends/atomic-sqlite-fts5-engine) · [SQLite BM25 semantics, updated Nov 28, 2026](https://www.sqlite.org/fts5.html) |
| Infino | Embedded BM25, hybrid | “Infino 0.11.26 takes 0.46× of Lucene's time on top-k queries” | Nov 2026 benchmark records linked from the project. Its 1M object-storage benchmark reports 125 µs warm p50. [Infino benchmarks](https://infino.ai/benchmarks/) · [Reproduction](https://github.com/infino-ai/infino#performance) |
| Kosha | BM25, hybrid | “Kosha p50 with its result cache on” (2.1 ms) | Nov 28–29, 2026. The same workload gives 13.8 ms with the cache off. [Benchmark](https://getkosha.dev/benchmarks/) · [Source](https://github.com/decover-tech/kosha) |
| Seismic | Approximate sparse retrieval | “Seismic is even faster than PISA in lexical retrieval, but this comes at effectiveness reductions.” | 2026 proceedings. Table 3 reports 0.04 ms p50 and 0.216 nDCG@10 for lexical BM25. [Fröbe et al.](https://downloads.webis.de/publications/papers/froebe_2026a.pdf#page=10) · [Source](https://github.com/TusKANNy/seismic) |
| Vajra | In-memory BM25 | “Vajra is ~1.3-1.6x faster than BM25S on single queries across corpus sizes” | Jan 2025. Author's BEIR and Wikipedia tests. [Vajra benchmark](https://github.com/aiexplorations/vajra_bm25#benchmarks) |
| XERJ | BM25, kNN, hybrid | “NFCorpus, EmbeddingGemma … 2.3 / 3.6 … 0.7 / 4.5” | Nov 2026. Top-10 warm p50/p95 ms for XERJ BM25 and SQLite FTS5. [Benchmark source](https://github.com/xerj-org/xerj/blob/main/benchmarks/query-1-2026-11/README.md) |
| ParadeDB | PostgreSQL BM25, hybrid | “a ~47x P99 latency gap opened” | Jun 2, 2026. Open-loop BM25 versus PostgreSQL built-in FTS. The Dec 7, 2026 follow-up measures concurrent writes and reads. [Benchmark](https://www.paradedb.com/blog/benchmarker-iteration) · [Dec 7 benchmark](https://www.paradedb.com/blog/faster-reads-under-concurrent-writes) |
| ZBSearch | Embedded JavaScript BM25 | “ZBSearch (BM25) … Completed … 6.4 s … 25,126 … 6.37 ms … 57 ms … 83 ms” | Nov 2026. Large-index run, v4.0.3, table includes build time, indexing throughput, and latency distribution. [Large indexes](https://www.zbsearch.dev/benchmarks/large-indexes) |
| lucivy | BM25 with substring indexing | “114 ms for 1.6 ms of fast field” | Sep 5, 2026 comparison linked from source. This describes fetching a stored document per hit versus reading its ID via a fast field, a substring benchmark. [Benchmark and constraints](https://github.com/L-Defraiteur/lucivy) |
| InfiniSearch | Suffix arrays and BM25-based ranking | “InfiniSearch … 1.22 … 326 … 32.7 … 68.2” | Nov 2026. Build hours, index GB, median and p90 seconds on 50 expanded MS MARCO v2.1 topics. [Paper](https://borowiecki.dev/pdf/2611.36106#page=7) |

| IResearch / SereneDB | BM25, hybrid | “144 best … 240 best … 733 best” | Mar 18, 2026. IResearch's Wikipedia OR category in µs for COUNT, top 100, and top 100 with count. [SereneDB benchmark](https://serenedb.com/blog/search-benchmark-game-overview) |
| Summa | Tantivy-derived BM25 | “Tantivy 0.26 on the same run took 532, 875, 428 and 927 µs” | Oct 15, 2026. Summa's comparison on 5M Wikipedia articles uses differing analyzers and reports multiple cutoffs. [Summa benchmark](https://spacefrontiers.github.io/summa/blog/summa-vs-lucene/) |
| Manticore Search | Full-text, hybrid | “5.03x faster than tuned Elasticsearch 9.4.3 for selected typical DevOps queries on 10M Nginx logs” | 2026 repository claim. The workload mixes query types. The separate Nov 2 report includes judged retrieval and one timing pass. [Manticore source](https://github.com/manticoresoftware/manticoresearch) · [Nov 2 benchmark](https://github.com/manticoresoftware/search-quality-benchmark) |
| JASS | Impact-ordered BM25 | “JASS to be substantially faster than Lucene, with both approaches yielding the same effectiveness” | SIGIR 2022. Exact comparison on the paper's workload. [Original study](https://jmmackenzie.io/pdf/tmpl22-sigir.pdf#page=5) |
| PyTerrier | Terrier BM25, sparse pipeline | “PyTerrier … 20.25 … 26.32 … 26.81 … 0.266” | 2026 proceedings. Lexical p50/p90/p99 in ms and nDCG@10. [Fröbe et al.](https://downloads.webis.de/publications/papers/froebe_2026a.pdf#page=10) |
| Apache Pinot prototype | Lucene BM25, hybrid SQL | “one 16-vCPU node answers brand-scoped vector, BM25 and client-fused hybrid searches in 6.5–9 ms (p50)” | Nov 8, 2026. 277M-product brand-scoped query benchmark. [Paper](https://borowiecki.dev/pdf/2611.11031#page=1) |

Searches covered primary project repositories, author benchmark tables, 2025–2026 proceedings, and newer BM25/lexical engines linked by those sources. No source supplied a common Quora benchmark spanning this field. Published values cannot establish an overall speed rank.

## XPS protocol

The benchmark uses an Intel Core i7-11800H with eight physical cores and 16 logical CPUs. The timing process and loopback servers share CPUs 3, 4, 11, and 12, a lane with two physical cores. Eight and 16 are concurrent clients on the same lane. Each timed pass is gated at five-minute load below 8. CPU package temperature and the 1-, 5-, and 15-minute Linux load averages are recorded at both ends. The shared timing lock prevents overlap with other runs that use it.

The BEIR Quora corpus contains 522,931 passages. The pinned 1,000-query seed-42 test cohort and BEIR judgments are verified by the [split guard](SPLITS.md). Optimization runs use only the separate 512-query calibration cohort. All engines request an extra hit for Quora and remove the query's own passage ID before scoring. The scorer calculates graded NDCG@10 and Recall@100, exact ordered-list equality and unordered overlap against Brain. Each cutoff gets an untimed warm-up pass and three timed passes per client count. Every pass submits each query once. Latency includes retrieval through passage IDs. Loopback HTTP includes parsing and transport.

Brain sees the original text and runs its pinned analyzer in process. Configurable rivals take the same terms after the analyzer and a lossless word-ID mapping, so their measured query times exclude that analysis and their measured build times exclude the common preprocessing. Native BM25 formulas, tie breaks, and ranking heuristics can differ. Meilisearch and Typesense use their lexical ranking algorithms.

## Quora results

### Top 10

| Engine | Transport | p50 ms | p95 ms | p99 ms | QPS @1 | QPS @8 | QPS @16 | Build s | Index MiB | NDCG@10 | Recall@100 | Exact vs Brain |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| PISA | in-process | 0.239093 | 1.017462 | 1.558733 | 2,928.93 | 2,911.40 | 3,217.77 | 2.52 | 76.34 | 0.804363 | — | 0.136000 |
| Brain plain BM25 | in-process | 0.460626 | 2.045062 | 3.413073 | 1,456.80 | 3,634.19 | 3,535.49 | 3.41 | 49.79 | 0.803577 | — | 0.410000 |
| Brain keyword | in-process | 0.573245 | 2.296218 | 3.833906 | 1,242.56 | 2,946.59 | 2,993.57 | 3.25 | 49.79 | 0.801589 | — | 1.000000 |
| Infino | in-process | 0.632691 | 0.988539 | 1.227573 | 1,507.93 | 2,049.19 | 1,998.28 | 1.72 | 30.78 | 0.803864 | — | 0.355000 |
| Lucene / Anserini | in-process | 0.659154 | 1.461399 | 2.439673 | 1,128.05 | 2,597.04 | 2,682.44 | 7.83 | 14.85 | 0.804039 | — | 0.227000 |
| bm25s | in-process | 0.665792 | 0.935939 | 1.141722 | 1,480.60 | 3,024.61 | 2,970.10 | 8.91 | 37.80 | 0.802948 | — | 0.100000 |
| Brain hybrid | in-process | 0.904932 | 2.854187 | 4.619873 | 858.46 | 2,215.85 | 2,213.37 | 3.19 | 379.23 | 0.832125 | — | 0.000000 |
| LanceDB | in-process | 1.094675 | 2.397580 | 3.530829 | 775.20 | 1,724.38 | 1,802.69 | 1.52 | 28.34 | 0.804000 | — | 0.133000 |
| Tantivy | in-process | 1.553166 | 2.313899 | 2.830216 | 710.60 | 1,435.38 | 1,423.58 | 1.67 | 9.54 | 0.805363 | — | 0.320000 |
| Elasticsearch | loopback HTTP | 1.916749 | 2.820065 | 3.507297 | 496.36 | 1,022.48 | 1,162.33 | 12.59 | 29.47 | 0.804063 | — | 0.366000 |

Brain keyword ranks p50 #3/10, p95 #6/10, p99 #9/10, QPS@1 #5/10, QPS@8 #3/10, QPS@16 #3/10, build time #6/10, index size #7/10, NDCG@10 #10/10.

### Top 100

| Engine | Transport | p50 ms | p95 ms | p99 ms | QPS @1 | QPS @8 | QPS @16 | Build s | Index MiB | NDCG@10 | Recall@100 | Exact vs Brain |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| PISA | in-process | 0.540788 | 1.636310 | 2.515116 | 1,484.30 | 1,658.22 | 1,516.34 | 2.52 | 76.34 | 0.804860 | 0.975509 | 0.001000 |
| bm25s | in-process | 0.673027 | 0.887422 | 1.025319 | 1,485.06 | 3,028.47 | 2,938.46 | 8.91 | 37.80 | 0.802754 | 0.973944 | 0.001000 |
| Infino | in-process | 0.795384 | 1.269013 | 1.562862 | 1,188.71 | 1,688.43 | 1,723.25 | 1.72 | 30.78 | 0.803864 | 0.974278 | 0.020000 |
| Brain plain BM25 | in-process | 0.882873 | 3.127106 | 5.407573 | 837.98 | 1,963.87 | 2,046.95 | 3.41 | 49.79 | 0.803318 | 0.974278 | 0.037000 |
| Brain keyword | in-process | 1.019601 | 3.203366 | 5.501107 | 750.91 | 1,770.33 | 1,723.74 | 3.25 | 49.79 | 0.801562 | 0.974580 | 1.000000 |
| Brain hybrid | in-process | 1.312441 | 3.600305 | 5.765681 | 606.87 | 1,547.05 | 1,557.59 | 3.19 | 379.23 | 0.834943 | 0.979554 | 0.000000 |
| Lucene / Anserini | in-process | 1.576739 | 2.411586 | 3.237891 | 519.56 | 1,177.45 | 1,179.13 | 7.83 | 14.85 | 0.804039 | 0.972944 | 0.001000 |
| Tantivy | in-process | 1.599652 | 2.356050 | 2.820480 | 690.91 | 1,406.99 | 1,389.42 | 1.67 | 9.54 | 0.805363 | 0.976009 | 0.025000 |
| LanceDB | in-process | 1.972579 | 3.988603 | 5.618382 | 449.85 | 908.48 | 952.16 | 1.52 | 28.34 | 0.802203 | 0.974278 | 0.001000 |
| Elasticsearch | loopback HTTP | 3.051861 | 4.164123 | 4.987230 | 313.67 | 790.02 | 817.47 | 12.59 | 29.47 | 0.804063 | 0.974278 | 0.028000 |

Brain keyword ranks p50 #5/10, p95 #7/10, p99 #8/10, QPS@1 #5/10, QPS@8 #3/10, QPS@16 #3/10, build time #6/10, index size #7/10, NDCG@10 #10/10, Recall@100 #4/10.

The measured hybrid top-10 NDCG is 0.832125. Its rebuilt graph SHA-256 is `05b3e6dab2c95d6c475576ba98f35da25727c2c356f747879c01ddfc9e2778bf`. The keyword score matches the prior value to the reported six decimals. The loopback server uses the same corpus and scoring program as the in-process runs. Its client-side timings include HTTP and result decoding. [Per-run and median CSV](bench/field-quora-results.csv) · [Pairwise agreement](bench/field-quora-agreement.csv) · [1080 × 1350 chart](bench/quora-1080x1350.png)

## Keyword profiling and optimization

The 512-query calibration split selected the column layout. All four variants produced identical ordered IDs for all 512 queries at both cutoffs. The ranker retains the frozen query analyzer, BM25 score, candidate pool, bigram weight, and tie ordering. The hybrid ranker continues to use plain BM25 during fusion.

Linux denied `perf` even for its software task-clock event (`perf_event_paranoid=4`). The field driver instead timestamps analysis, Tantivy retrieval, ID resolution, passage lookup, coverage, and sorting. It uses a separate profiled pass from the uninstrumented latency runs. The baseline top-100 profile spent 582.909 ms in Tantivy BM25, 277.569 ms reading stored passages, and 185.319 ms re-analyzing passages and counting bigrams, summed across 512 queries. [Stage totals and host telemetry](bench/field-profile.csv)

| Cumulative variant | k=10 p50 ms | k=10 p95 ms | k=10 QPS@16 | k=100 p50 ms | k=100 p95 ms | k=100 QPS@16 | Index MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Baseline | 0.709226 | 2.431707 | 2,381.78 | 1.681362 | 3.988612 | 1,162.21 | 32.37 |
| 1. Stream bigram coverage | 0.750581 | 2.563396 | 2,254.32 | 1.837278 | 4.396316 | 1,054.58 | 32.37 |
| 2. Store analyzed passage tokens | 0.639186 | 2.331849 | 2,702.29 | 1.423547 | 3.862069 | 1,355.22 | 48.77 |
| 3. Read tokens from a fast field | 0.607340 | 2.449206 | 2,598.25 | 1.075210 | 3.459320 | 1,827.32 | 49.79 |

- Streaming replaced each passage's temporary hash set with a bitset of matched query bigrams and reused the text analyzer across candidates. The isolated version regressed on every latency and QPS measure shown. Analysis and stemming still ran for every candidate.
- Stored tokens moved stemming and stop-word analysis to build time. Candidate scoring still fetched full stored documents and shared their cache. This improved the measured top-10 p95 and QPS@16 relative to streaming.
- The bytes fast field reads the same analyzed sequence directly by segment and document ID and reuses a decode buffer. Compared with stored tokens, it improved top-100 p50 by 24.5% and QPS@16 by 34.8%. Its top-10 p95 and QPS@16 gave back part of the previous improvement. It adds 17.42 MiB to the baseline index. Existing indexes retain an exact fallback to stored passage text. [Calibration runs](bench/field-calibration.csv)

PISA uses block-max MaxScore with precomputed bounds. Brain uses Tantivy's block-max WAND and spends most of its remaining query time in BM25 traversal. The reranking changes leave that traversal intact. PISA's held-out lead shows the limits of removing reranking overhead alone. Different pruning, posting layout, and length norms are plausible contributors. The profiling data isolates Brain's cost, and it does not establish those contributions individually.

## Reproduce

The benchmark runs on Linux with Python 3.11 or later, Cargo, unzip, and the Python packages in [field-requirements.txt](bench/field-requirements.txt). The timing command expects an exclusive CPU lane, a Linux package temperature sensor, and the selected Docker images already installed. Lucene uses JDK 21 and the Anserini 2.4.0 fat JAR from the Pyserini 2.5.0 distribution. Set `JAVA_HOME` to the JDK and `BENCH_ANSERINI_JAR` to the JAR path. The Docker adapter pins CPU affinity, binds a loopback port, disables retained container logs and uses an automatically removed data volume.

Extract the original [BEIR Quora archive](https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/quora.zip) so that `BENCH_DATA/quora/corpus.jsonl` exists. The runner regenerates the exact seed-42 ledger input if `q1000.json` is absent. It validates the committed split and corpus checksums. For MS MARCO use the original [BEIR passage archive](https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/msmarco.zip). The measured archive SHA-256 is `f46aed8343564261c27228b7cf22dde5c9a70143fe34dc3c589bd5322308712a`.

Set `BENCH_MODEL` and `BENCH_GRAPH` for the optional Brain hybrid row. The graph must map the pinned Potion vector snapshot to BEIR passage IDs. Use `bench/quora.py prepare` with the original snapshot, including its SQLite chunk mapping. Supplying a graph reuses it during the benchmark, so reported hybrid build time covers the text index and graph attachment. The index size includes the graph. [Pinned Potion checkpoint, March 27, 2026](https://huggingface.co/minishlab/potion-base-8M/commit/bf8b056651a2c21b8d2565580b8569da283cab23)

```sh
export BENCH_DATA=/path/to/beir
export BENCH_MSMARCO=/path/to/msmarco.zip
export BENCH_WORK=/path/to/scratch
export BENCH_OUTPUT=/path/to/benchmark-results
export BENCH_LANE=3,4,11,12
export BENCH_TEMPERATURE=/sys/class/hwmon/hwmonN/temp1_input
scripts/bench-all.sh
```

`BENCH_ENGINES` and `BENCH_SCALE_ENGINES` select space-separated adapters. With `BENCH_MSMARCO_PASSAGES=2000000`, the scale corpus is the original JSONL's first 2,000,000 passages in file order. Use a fresh output directory for an independent rerun. Rankings and per-query latency samples are written outside Git by the runner. The committed CSVs contain the per-pass and median results and pairwise top-k agreement without passage text or query strings.
