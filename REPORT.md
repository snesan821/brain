# Brain scored BM25 latency on BEIR Quora

December 9, 2026, Intel Core i7-11800H, CPU only. The scored BM25 seek change preserved all 1,000 ordered top tens and NDCG@10. The first same-session run measured 0.432 ms p50 for the candidate, 0.401 ms for Brain `71ad346` scored BM25, and 0.234 ms for PISA. The candidate is available through the existing Rust `--scored-bm25` flag. Default Rust keyword and Python search keep their existing execution paths.

## Held-out measurements

The field runner measures warm in-process search with query-result caching disabled. It includes Brain's query analysis and document ID lookup. As in the December 8 comparison, PISA consumes terms pre-analyzed with Brain's analyzer and mapped losslessly to token IDs. The pinned `pyterrier-pisa==0.4.9` adapter runs single-threaded block-max MaxScore with `k1=1.2` and `b=0.75`; the 16-client pass issues independent requests. CPU affinity was `2,5,10,13`. Each mode makes a warm-up and three passes per client count. The table uses the medians of the serial-pass percentiles and timed-pass throughputs. Each engine requests 11 results, removes self matches and duplicate document IDs, and retains the first ten. The corpus and the 1,000 seed-42 queries match the [split ledger](SPLITS.md).

Ordered top-10 agreement and NDCG@10 delta use the scored plain BM25 row from `71ad346` as the reference. Keyword mode also performs phrase reranking. The candidate matched **1,000/1,000 ordered top tens** in its own keyword mode, with NDCG@10 delta `0.000000` against the corresponding reference keyword mode. Both ordered-ranking hashes match the [committed December 8 fingerprints](bench/quora-exact.json).

### Attempt 1

| Engine / mode | Cached? | p50 (ms) | p95 (ms) | QPS@1 | QPS@16 | NDCG@10 | Ordered top-10 agreement and NDCG@10 delta |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| PISA control | No | 0.234461 | 0.990561 | 3,006 | 2,985 | 0.804363 | 259/1,000 · +0.000786 |
| Brain `71ad346`, scored BM25 | No | 0.400701 | 1.703071 | 1,720 | 4,675 | 0.803577 | 1,000/1,000 · 0.000000 |
| Brain `71ad346`, embedded BM25 | No | 0.427038 | 1.949127 | 1,558 | 3,778 | 0.803577 | 1,000/1,000 · 0.000000 |
| Brain `71ad346`, default keyword | No | 0.523911 | 2.258955 | 1,322 | 3,218 | 0.801589 | 410/1,000 · −0.001988 |
| Brain `71ad346`, scored keyword | No | 0.588242 | 2.331351 | 1,232 | 3,234 | 0.801589 | 410/1,000 · −0.001988 |
| Brain candidate, scored BM25 | No | 0.431565 | 1.858875 | 1,606 | 4,013 | 0.803577 | 1,000/1,000 · 0.000000 |
| Brain candidate, scored keyword (`--scored-bm25`) | No | 0.653367 | 2.593023 | 1,107 | 3,202 | 0.801589 | 410/1,000 · −0.001988 |

The December 8 reference was PISA **0.233610 ms** p50 and Brain scored BM25 **0.375530 ms** p50. Their p95 values were **0.960564/1.646451 ms**, QPS@1 was **3,053/1,830**, QPS@16 was **3,010/4,947**, and NDCG@10 was **0.804363/0.803577**, respectively. The December 8 scored BM25 result matched all 1,000 ordered top tens of the embedded BM25 reference. [December 8 raw pass summaries](bench/field-quora-scored.csv)

### Control drift

| Attempt start (MST) | PISA p50 (ms) | Delta from 0.234 ms | PISA load at serial-pass start (1/5/15 min) | PISA package temperature during serial passes | Cooldown |
| --- | ---: | ---: | --- | --- | --- |
| December 9, 10:03:32 | 0.234461 | +0.20% | 2.64 / 2.39 / 1.47 | 96–100 °C | Within band |

Reference scored BM25 ran at five-minute load 2.61–2.62. Candidate scored BM25 ran later at 3.05 and the candidate keyword runs started at 3.44. Package temperatures reached 100 °C. The PISA p50 was inside the 0.2106–0.2574 ms band. A second run reverses the order of the Brain BM25 builds to check the effect of the session's load change.

## Calibration and design

Candidate selection used only the 512 dev queries from the split ledger and the [registered seek variants](bench/scored-seek-experiments.md). The exact ranking and NDCG@10 matched for all variants across those queries (0.818779). Across the calibration runs, reference scored BM25 p50 ranged from 0.338 to 0.360 ms, the near seek with exponential bracketing from 0.352 to 0.393 ms, the near seek with binary search from 0.333 to 0.342 ms, and the score-only scan of exclusive ranges from 0.335 to 0.352 ms. The binary-search variant had the lowest median of the measured p50s. Its calibration QPS@16 ranged from 4,510 to 4,739, compared with 4,619 to 4,864 for the reference. The source was frozen at `dd5797d` before held-out timings.

The field profiler requested 11 keyword results over the 512 calibration queries. On the last calibration sweep, reference BM25 traversal took 338.92 ms of 349.70 ms total (96.9%) at 96 °C. The candidate took 313.94 ms of 324.53 ms total (96.7%) at 99–100 °C. Reference analysis took 2.23 ms, document ID lookup 1.44 ms, passage fetch 1.79 ms, phrase coverage 5.16 ms, and final sort 0.15 ms. Linux restricted hardware performance counters, so these measurements use the field runner's stage instrumentation. The i7-11800H exposes AVX2 and AVX-512, and the tested code is scalar. The index already stores uncompressed document IDs and exact `f32` contributions.

A seek checks the immediate next block before looking farther in the block directory. In the selected block it checks the first four posting positions and switches to binary search for a longer jump. Both operations return the same lower bound the reference would find. Cursor ordering, accumulation order, pruning bounds and the collector are preserved. The test covers adjacent positions, long jumps, full and partial blocks and the terminal sentinel. The zero-allocation traversal test still covers one term, multiple terms and queries with a missing term.

The scored snapshot measured **117,175,844 bytes** (111.75 MiB) with either binary and uses the same `scored-v1` files. The embedded snapshot measured **80,125,971 bytes** (76.41 MiB). Warm calibration search processes peaked at 47,448–47,580 KiB RSS for the reference and 47,280–47,548 KiB for the binary-seek candidate in the final calibration sweep. The seek uses the existing posting data and search scratch. No result cache or resident service was introduced.

## Paper verification

- **AgentIR: A Workload-Adaptive Cascade Retrieval Substrate for Long-Term Conversational Memory**, Aojie Yuan, Haiyue Zhang and Shahin Nazarian, May 24, 2026. The dense-channel cascade is evaluated on LongMemEval and LoCoMo using task quality. Its separate Table 5 PISA comparison uses mean top-100 latency on a Jetstream2 VM across eight BEIR datasets (NFCorpus, SciFact, ArguAna, SciDocs, FiQA, TREC-COVID, Quora and NQ). The 10.9× geometric mean compares AgentIR's eight-thread inter-query SIMD run with one-thread PISA BlockMax-WAND. Quora is 0.17 ms vs 3.49 ms in that experiment. The PISA comparison permits differences in NDCG@10 of up to 0.020 and uses different analyzers. The quality comparison does not establish ordered top-ten equality. The paper also evaluates a separate GPU backend. The CPU result cannot substantiate a single-query top-ten BM25 win at Brain's parity contract. [arXiv abstract](https://arxiv.org/abs/2605.25092) · [arXiv PDF, §§4.5, 5.6 and 5.9](https://arxiv.org/pdf/2605.25092)
- **The abc index: Exact Retrieval for Learned Sparse Representations**, Rossano Venturini, November 21, 2026. The paper verifies CPU term-at-a-time retrieval with cache-sized document blocks, Block-Max MaxScore, binary packing and graph-bisection doc-ID ordering. It runs on a Core Ultra 7 265K with MS MARCO passage vectors precomputed by CoCondenser, OS-gte, SparseUp and SPLARE. The benchmark compares learned-sparse indexes including Lucene, Qdrant, BMP and RISE, and uses RISE as its reported proxy for PISA in the learned-sparse field. The packed `f32` variant returns the exact full-precision top-k. At k=10 the `u8` variants achieve 0.9922–0.9986 recall against that reference, so their speed claims apply to quantized weights. The paper gives a CPU indexing lead and leaves Quora BM25 and Brain's ordered-ranking contract untested. [arXiv abstract](https://arxiv.org/abs/2611.28555) · [arXiv PDF, §§3, 5 and 6](https://arxiv.org/pdf/2611.28555)

## Next measurement

Prototype packed document gaps within the existing 128-posting blocks. Keep block-end IDs, original posting order and the exact `f32` scores. Decode a packed block once per cursor visit using a stack buffer, then reuse that buffer across seeks within the block. Count decoded blocks and posting probes on the calibration queries to see whether the smaller working set pays for decode work. Freeze a winner before running the rank fingerprint gate and the paired PISA control.
