# Exact BM25 retrieval on BEIR Quora

December 9, 2026, Intel Core i7-11800H. **PARTIAL**. In the final three paired runs, dense-term lookup with packed postings measured **1.017727 ms** median serial p50, against **0.815332 ms** for PISA. The median same-pair Brain/PISA ratio was **1.255**. Brain retained **1,000/1,000** ordered top tens and **0.803577 NDCG@10** in every run. The packed index used **107,658,660 bytes**, 8.1% below the original scored index.

## Held-out pairs

Each row reports the medians of three timed passes for that engine and client count. A ratio below 1 favors Brain. The table retains every control retry in chronological order. PISA's reference band is 0.2106–0.2574 ms. Across 12 pairs, **0/12** controls were in band, Brain had the lower serial p50 in **0/12**, and Brain had higher QPS@16 in **12/12**. The other seven engines appear in the historical comparison below. Brain’s current nine-engine throughput rank is unchecked. [Per-pass measurements and host telemetry](bench/field-quora-packed.csv) · [Exactness checks and executable fingerprint](bench/quora-packed-verification.json)

| Trio / pair | Order | Brain p50 ms | PISA p50 ms | Ratio | Brain p95 / p99 ms | PISA p95 / p99 ms | QPS@16 Brain / PISA | Control in band |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1.1 | PISA → Brain | 1.118479 | 0.933394 | 1.198 | 6.089 / 13.040 | 7.878 / 11.061 | 1,436 / 454 | No |
| 1.2 | Brain → PISA | 0.963174 | 0.939234 | 1.025 | 7.292 / 12.677 | 7.101 / 9.307 | 1,439 / 387 | No |
| 1.3 | PISA → Brain | 1.170612 | 0.683733 | 1.712 | 5.851 / 9.918 | 2.489 / 4.537 | 1,353 / 494 | No |
| 2.1 | PISA → Brain | 0.933978 | 0.669699 | 1.395 | 6.966 / 13.948 | 2.791 / 4.602 | 2,460 / 655 | No |
| 2.2 | Brain → PISA | 0.953762 | 0.733438 | 1.300 | 4.615 / 7.918 | 2.952 / 4.877 | 2,219 / 706 | No |
| 2.3 | PISA → Brain | 0.840127 | 0.776945 | 1.081 | 4.408 / 7.886 | 3.736 / 5.250 | 1,734 / 961 | No |
| 3.1 | PISA → Brain | 1.013319 | 0.699179 | 1.449 | 4.940 / 8.634 | 4.665 / 5.941 | 1,959 / 689 | No |
| 3.2 | Brain → PISA | 1.276326 | 0.589711 | 2.164 | 7.997 / 13.997 | 2.214 / 3.234 | 1,950 / 608 | No |
| 3.3 | PISA → Brain | 0.992110 | 0.679367 | 1.460 | 4.159 / 7.229 | 2.735 / 4.834 | 1,746 / 1,046 | No |
| 4.1 | PISA → Brain | 1.008395 | 0.815332 | 1.237 | 5.652 / 8.816 | 3.801 / 5.623 | 1,869 / 550 | No |
| 4.2 | Brain → PISA | 1.094359 | 0.872036 | 1.255 | 6.684 / 10.914 | 4.087 / 6.530 | 1,842 / 553 | No |
| 4.3 | PISA → Brain | 1.017727 | 0.800102 | 1.272 | 4.838 / 8.683 | 5.145 / 7.860 | 1,930 / 611 | No |

All paired controls used 80,047,798 index bytes and scored 0.804363 NDCG@10. PISA returned the same ordered top tens in all 12 runs. Five-minute load at the start of serial passes ranged from 26.13 to 40.17, with package temperature samples of 96–100 °C. The registered comparison requires all three controls in one trio to be in band. The shared-host ratios are informational.

The Quora result missed the registered latency requirement. The two additional BEIR runs were conditional on meeting it. A release ranking requires the quiet-machine replay.

### Ranking and hybrid checks

The entire ordered top-ten list hash matched the committed reference in every pair. On a separately built snapshot of the same corpus, the embedded and scored readers also returned identical passage IDs and exact `f32` score bits for all 1,000 queries at depths 11 and 32. The same score-bit check passed when the candidate opened an older `scored-v1` snapshot produced by the reference writer. Depth 32 covers every lexical candidate used by the frozen hybrid fusion. With the same dense graph and encoder, fusion therefore receives identical inputs. The end-to-end hybrid NDCG@10 of **0.832125** comes from the December 8 run. A fresh end-to-end hybrid measurement is unchecked. Repeating it requires the original Quora vector graph and its pinned Potion encoder. [Ranking fingerprints](bench/quora-exact.json) · [Historical hybrid measurements](bench/field-quora-scored.csv)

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

Each engine performs an untimed warm-up with query-result caching disabled, followed by three passes at each of 1, 8 and 16 clients. The reported serial percentiles and QPS@16 are medians across the three corresponding passes. Index bytes sum all files for the measured engine, including Brain's stored passages and reranking data. Index build, index loading and offline quality scoring are outside the query timer. All new measurements use CPUs 5, 6, 13 and 14. Shared-host mode records load and package temperature at both ends of each pass. The latency gate requires a lower Brain p50 in all three pairs of a trio whose PISA controls are each within 0.2106–0.2574 ms. Ordered top-ten parity covers the held-out cohort and the 40-query fixture. QPS@16 rank and NDCG@10 are regression guards.

## Calibration baseline

The December 9 evening control ran PISA first, followed by the reference scored engine at `488a069`. Five-minute load at the start of their first serial passes was 43.29 and 43.75, respectively. The Brain/PISA p50 ratio was 1.094. The registered absolute control band applies to the held-out split. [Calibration pass summaries and telemetry](bench/field-quora-packed.csv)

| Engine | p50 ms | p95 ms | p99 ms | QPS@16 | Index bytes | Dev NDCG@10 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| PISA | 0.901935 | 7.131096 | 9.541735 | 378 | 80,047,798 | 0.823734 |
| **Brain scored BM25** | **0.986432** | **5.343809** | **9.999894** | **1,727** | **117,175,844** | **0.818779** |

The registered document-block variants share the same 128-posting boundary and exact little-endian score array. Full blocks store sorted document gaps, partial blocks store raw IDs, and a directory records the start of each encoded block. A cursor keeps its decoded IDs while it seeks within a block. Shallow WAND seeks can skip a block using its bound without decoding it. Existing uncompressed snapshots remain readable. Packed document offsets are 32-bit byte positions, so the writer rejects a packed document section of 4 GiB or more in one segment. The direct-rank strategy adds an in-memory prefix count and presence bitmap for each group of 64 document IDs in sufficiently frequent posting lists.

The pinned comparator uses the original Tantivy BM25 executor on the same immutable snapshot. A separate check compares the passage ID and every score bit at depths 11 and 32. The latter is the entire lexical input to the frozen hybrid configuration. Binary packing also appears in the November 21, 2026 *abc index* paper, which evaluated learned sparse representations on MS MARCO. The results here use Quora BM25 and Brain's ordered-ranking contract. [abc index, November 21, 2026](https://arxiv.org/abs/2611.28555)

## Candidate selection

All four variants ran three times on the 512 dev queries, rotating the order and pairing each measurement with PISA. The selection rule uses the median of the three serial p50s. The other columns show the median of the three corresponding session metrics. The time and throughput columns below describe Brain. [Every pass and control](bench/field-quora-packed.csv) · [Ranking and directory checks](bench/quora-packed-verification.json)

| Variant and source | p50 sweep 1 / 2 / 3, ms | Median p50 ms | p95 ms | QPS@16 | Median paired p50 ratio | Exact in each sweep |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Packed, scalar seek `21d3c51` | 1.111 / 0.880 / 1.142 | 1.111062 | 9.024 | 1,414 | 1.193 | 512/512 |
| Packed, AVX2 seek `b19453d` | 1.045 / 0.860 / 1.106 | 1.044864 | 6.427 | 1,755 | 1.217 | 512/512 |
| Packed, two-term merge `61ba6df` | 1.051 / 0.895 / 1.004 | 1.003733 | 7.219 | 1,583 | 1.525 | 512/512 |
| Packed, dense rank directory `2a8561b` | 0.888 / 0.926 / 0.986 | 0.926496 | 6.922 | 1,313 | 1.278 | 512/512 |

**Selected for held-out evaluation** — Packed, dense rank directory at `2a8561b`. Dense lookup had the lowest absolute dev p50. The scalar variant had the lowest median paired ratio, 1.193. Selection followed the registered absolute-p50 rule. All test pairs use the same frozen executable. The two-term variant was repaired on a synthetic fixture before the first dev sweep. The two-term commit includes a regression test in which both cursors stop in a final partial block.

After selection, a reverse-order dev control bracketed the sweeps. Reference Brain measured 1.109926 ms p50 and 1,679 QPS@16, followed by PISA at 0.799209 ms and 633 QPS@16. Their p50 ratio was 1.389.

### Directory cost

The density rule admitted 52 segment posting lists covering 1,436,535 of 4,197,102 postings. The bitmap and prefix-count arrays occupy 6,798,272 heap bytes plus their small lookup table. All packed variants have the same persistent layout.
The scalar process measured 17.18 ms from launch through opening the snapshot and exiting, with median peak RSS of 12,192 KiB.
The dense lookup process measured 27.08 ms from launch through opening the snapshot and exiting, with median peak RSS of 23,524 KiB.
These are seven alternating warm-filesystem runs per binary on the same index, using an empty profile query list. They include process startup.

## Next measurement

The dev queries supplied 3,652 term/segment occurrences. Their median observed maximum score was **78.1%** of the stored theoretical term maximum. Across 835,153 query-weighted posting blocks with a positive bound, the median observed-to-stored block maximum was **1.000**. The fraction below 0.95 was **0.000%**. These ratios come from the actual stored score and bound arrays.

Test one extra observed maximum per term in the exclusive-range scan. When it is at or below the collector cutoff, the cursor can seek to the next competing document because every intervening single-term score would be rejected. Keep the existing WAND pivot maxima and addition order. Count the exclusive postings and block decodes avoided on dev before a new frozen comparison.

## Reproduce

From this checkout on the Linux benchmark host, run the following command with the original extracted BEIR fixture. The script declares its Python dependencies, builds the locked Rust release examples, selects lane 5,6,13,14, checks the split and each ranking fingerprint, and writes a new results directory printed at startup.

```sh
PATH="$HOME/.cargo/bin:$PATH" uv run bench/quora_pairs.py /tmp/brain-speed-5-run/data
```

The default applies the quiet-host load gate. The reported shared-host run set `BRAIN_BENCH_SHARED_HOST=1` and supplied the frozen release executables through `--field` and `--evaluate`. One out-of-band control triggers a ten-minute cooldown and a complete repeat with the same binary, up to four trios. Each trio contains the raw rankings, pass summaries and ratios. The outer directory holds the binary hash and the 11- and 32-result score check.

## Verification

The locked Rust build passed 23 tests, including the Linux `strace` integration check. The 40-query fixture matched the default and scored BM25 payloads on both the 30-note demo and the generated 10,000-note corpus. Rust and Python also agreed on all 40 custom-settings queries on each corpus. The Python suite passed 206 tests. Gitleaks reported zero findings on the branch commits.
