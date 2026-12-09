# BEIR Quora search results

December 8, 2026, Intel Core i7-11800H, 522,931 passages. Brain ran the original
1,000 seed-42 BEIR test queries in the same order with the original qrels.
[Split and timing protocol](../SPLITS.md)

The first twelve rows come from the December 6–7 retrieval benchmark. Its load
column records one-minute load at collection time. Historical p50 and p95
ranges are copied as reported. New rows give the median of three serial passes
at each percentile, with the observed p50 range and the five-minute load at
the start of each pass. Quality comes from one warm-up pass per configuration.
QPS is the mean of three 15-second runs at eight concurrent clients. The new
Brain clients shared one process.

| engine | mode | kind | p50 ms | p95 ms | p99 ms | qps@8 | NDCG@10 | Recall@10 | timed | loadavg |
|---|---|---|---|---|---|---|---|---|---|---|
| brain keyword (FTS5 BM25) | keyword | in-process | 22.1 (20.0-25.3) | 69.0 (61.6-91.7) | 113.2 | 134 | 0.639 | 0.762 | 1000q x3 | 6.6 |
| brain keyword via brain-serve socket | keyword | local socket server | 17.6 (16.9-26.1) | 52.0 (50.8-85.0) | 70.1 | 50 | 0.639 | 0.762 | 1000q x3 | 4.6 |
| plain SQLite FTS5 (OR query) | keyword | in-process | 176.0 (175.3-180.6) | 364.5 (315.9-374.6) | 479.5 | - | 0.786 | 0.882 | 1000q x3 | 8.4 |
| Elasticsearch 9.2 BM25 | keyword | network | 5.3 (4.6-6.0) | 9.7 (7.8-10.8) | 11.9 | 723 | 0.803 | 0.895 | 1000q x3 | 13.8 |
| Meilisearch 1.59 (defaults) | keyword | network | 7.6 (6.7-8.5) | 14.1 (13.7-17.0) | 18.7 | 386 | 0.250 | 0.270 | 1000q x3 | 12.4 |
| Typesense 29.0 (prefix off, drop_tokens 10) | keyword | network | 65.1 (63.8-65.1) | 409.2 (400.5-426.0) | 908.3 | 23 | 0.279 | 0.295 | 1000q x3 | 5.0 |
| MongoDB 8 $text | keyword | network | 144.9 (137.7-146.5) | 1781.0 (1778.6-1817.3) | 2233.9 | 9 | 0.632 | 0.765 | 200q x3 | 6.2 |
| PostgreSQL 17 tsvector+GIN ts_rank | keyword | network | 332.4 (291.6-353.5) | 1555.0 (1448.1-1616.2) | 2183.0 | 7 | 0.589 | 0.716 | 200q x3 | 13.6 |
| brain hybrid (BM25+potion vectors, RRF) | hybrid | in-process | 84.4 (83.9-84.4) | 91.1 (90.6-91.7) | 95.6 | 32 | 0.743 | 0.881 | 1000q x3 | 1.3 |
| brain hybrid via brain-serve socket | hybrid | local socket server | 83.8 (83.8-84.0) | 90.1 (90.1-91.1) | 91.1 | 13 | 0.733 | 0.870 | 100q x3 | 2.2 |
| pgvector HNSW (same potion vectors) | vector | network | 3.5 (2.9-3.7) | 5.8 (4.4-5.9) | 8.1 | 1244 | 0.758 | 0.836 | 1000q x3 | 15.0 |
| Postgres FTS + pgvector, client RRF | hybrid | network | 398.3 (378.4-412.4) | 1326.6 (1303.3-1336.6) | 2265.8 | 8 | 0.731 | 0.868 | 100q x3 | 14.1 |
| Brain Rust BM25 + bigrams | keyword | in-process | 0.757032 (0.750688–0.766491) | 2.559824 | 4.082230 | 5262 | 0.801589 | 0.895364 | 1000q × 3 | 2.54 / 2.54 / 2.52 |
| Brain Rust BM25 + Potion HNSW | hybrid | in-process | 0.986979 (0.975625–1.050126) | 3.121925 | 4.851766 | 4609 | 0.832125 | 0.907356 | 1000q × 3 | 3.54 / 3.54 / 3.53 |

## Brain timing passes

The load triples below are one-, five-, and fifteen-minute Linux load averages
at the beginning and end of each pass.

| Mode | Pass | p50 ms | p95 ms | p99 ms | Start load | End load |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| keyword | 1 | 0.750688 | 2.581042 | 4.056756 | 3.08 / 2.54 / 2.89 | 3.08 / 2.54 / 2.89 |
| keyword | 2 | 0.766491 | 2.559824 | 4.087717 | 3.08 / 2.54 / 2.89 | 2.91 / 2.52 / 2.88 |
| keyword | 3 | 0.757032 | 2.550952 | 4.082230 | 2.91 / 2.52 / 2.88 | 2.91 / 2.52 / 2.88 |
| hybrid | 1 | 1.050126 | 3.153461 | 5.073581 | 6.60 / 3.54 / 3.21 | 6.60 / 3.54 / 3.21 |
| hybrid | 2 | 0.975625 | 3.121925 | 4.851766 | 6.60 / 3.54 / 3.21 | 6.31 / 3.53 / 3.20 |
| hybrid | 3 | 0.986979 | 3.051709 | 4.705823 | 6.31 / 3.53 / 3.20 | 6.31 / 3.53 / 3.20 |

| Mode | Throughput pass | QPS | Start load | End load |
| --- | ---: | ---: | --- | --- |
| keyword | 1 | 5876.7 | 2.91 / 2.52 / 2.88 | 4.33 / 2.85 / 2.98 |
| keyword | 2 | 5114.3 | 4.33 / 2.85 / 2.98 | 5.44 / 3.17 / 3.08 |
| keyword | 3 | 4794.6 | 5.44 / 3.17 / 3.08 | 6.60 / 3.54 / 3.21 |
| hybrid | 1 | 4708.8 | 6.31 / 3.53 / 3.20 | 6.97 / 3.81 / 3.30 |
| hybrid | 2 | 4703.0 | 6.97 / 3.81 / 3.30 | 7.43 / 4.07 / 3.40 |
| hybrid | 3 | 4414.1 | 7.43 / 4.07 / 3.40 | 8.09 / 4.38 / 3.51 |

[Metrics and load logs](quora-calibration-metrics.json) · [Keyword query scores](quora-calibration-keyword.csv) ·
[Hybrid query scores](quora-calibration-hybrid.csv) · [1080 × 1350 chart](quora-calibration-1080x1350.png)
