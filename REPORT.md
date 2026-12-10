# Exact BM25 retrieval on BEIR Quora

## Historical nine-engine comparison

The December 8, 2026 survey on the Intel Core i7-11800H ran all nine engines on the same 522,931 passages and 1,000 test queries. The Brain row uses the keyword configuration from that survey. Times are milliseconds per warm serial query. QPS uses 16 concurrent clients on two physical cores. [Per-pass measurements](bench/field-quora-results.csv)

| p50 rank | Engine | p50 ms | p95 ms | p99 ms | QPS@16 | NDCG@10 |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | PISA | 0.239093 | 1.017462 | 1.558733 | 3,218 | 0.804363 |
| **2** | **Brain keyword** | **0.573245** | **2.296218** | **3.833906** | **2,994** | **0.801589** |
| 3 | Lucene / Anserini | 0.659154 | 1.461399 | 2.439673 | 2,682 | 0.804039 |
| 4 | Qdrant BM25 | 1.346738 | 3.579327 | 5.223720 | 1,291 | 0.804239 |
| 5 | Tantivy | 1.553166 | 2.313899 | 2.830216 | 1,424 | 0.805363 |
| 6 | SeekStorm | 1.652693 | 2.804300 | 3.385446 | 824 | 0.803514 |
| 7 | OpenSearch | 1.763285 | 2.805141 | 3.332058 | 1,087 | 0.804063 |
| 8 | Meilisearch | 1.893821 | 2.862572 | 4.008112 | 1,174 | 0.584967 |
| 9 | Elasticsearch | 1.916749 | 2.820065 | 3.507297 | 1,162 | 0.804063 |

A separate December 8 plain scored-BM25 run reached 4,947 QPS@16 and 0.375530 ms p50. The hybrid configuration scored 0.832125 NDCG@10. The December 9 morning reference at `488a069` measured 0.374596 ms p50 against PISA's 0.233911 ms. [December 8 scored runs](bench/field-quora-scored.csv) · [December 9 morning runs](bench/field-quora-seek.csv)

## Method

The split ledger fixes the corpus checksum, query IDs, order and judgments. Candidate selection uses 512 dev queries. Held-out evaluation uses the 1,000 seed-42 queries. Each engine requests 11 results, removes the query's own document and duplicate IDs, then retains ten. Brain analyzes raw queries in process. PISA takes the pre-analyzed token IDs through the pinned PyTerrier adapter, with block-max MaxScore, one retrieval thread, BM25 k1 of 1.2 and b of 0.75. The engines have different BM25 arithmetic and tie-breaking rules. Exactness compares Brain with its own reference. [Split ledger](SPLITS.md) · [Registered variants and protocol](bench/scored-seek-experiments.md)

Each engine performs an untimed warm-up with query-result caching disabled, followed by three passes at each of 1, 8 and 16 clients. The reported serial percentiles and QPS@16 are medians across the three corresponding passes. Index bytes sum all files for the measured engine, including Brain's stored passages and reranking data. Index build, index loading and offline quality scoring are outside the query timer. All new measurements use CPUs 5, 6, 13 and 14. Shared-host mode records load and package temperature at both ends of each pass. The control band is 0.2106–0.2574 ms on the held-out cohort.

## Calibration baseline

The December 9 evening control ran PISA first, followed by the reference scored engine at `488a069`. Five-minute load at the start of their first serial passes was 43.29 and 43.75, respectively. The Brain/PISA p50 ratio was 1.094. The registered absolute control band applies to the held-out split. [Calibration pass summaries and telemetry](bench/field-quora-packed.csv)

| Engine | p50 ms | p95 ms | p99 ms | QPS@16 | Index bytes | Dev NDCG@10 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| PISA | 0.901935 | 7.131096 | 9.541735 | 378 | 80,047,798 | 0.823734 |
| **Brain scored BM25** | **0.986432** | **5.343809** | **9.999894** | **1,727** | **117,175,844** | **0.818779** |
