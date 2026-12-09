# Brain scored BM25 latency on BEIR Quora

December 9, 2026, Intel Core i7-11800H, CPU only. Scored BM25 p50 fell from **0.407242 ms to 0.374596 ms** in the final paired run, an **8.0%** improvement with **1,000/1,000 identical ordered top tens** and identical NDCG@10. A reverse-order run measured **0.372125 ms**. Both beat Brain’s December 8 p50 of 0.375530 ms. PISA remained faster at **0.233911 ms** in the final session. The result is partial. A first run with rising load showed a regression, so the speedup has mixed evidence across sessions.

## Held-out measurements

The field runner measures warm in-process search with query-result caching disabled. It includes Brain's query analysis and document ID lookup. As in the December 8 comparison, PISA consumes terms pre-analyzed with Brain's analyzer and mapped losslessly to token IDs. The pinned `pyterrier-pisa==0.4.9` adapter runs single-threaded block-max MaxScore with `k1=1.2` and `b=0.75`; the 16-client pass issues independent requests. CPU affinity was `2,5,10,13`. Each mode makes a warm-up and three passes per client count. The table uses the medians of the serial-pass percentiles and timed-pass throughputs. Each engine requests 11 results, removes self matches and duplicate document IDs, and retains the first ten. The corpus and the 1,000 seed-42 queries match the [split ledger](SPLITS.md). [Per-pass summaries and telemetry](bench/field-quora-seek.csv)

Ordered top-10 agreement and NDCG@10 delta use the scored plain BM25 row from `71ad346` as the reference. Keyword mode also performs phrase reranking. The candidate matched **1,000/1,000 ordered top tens** in its own keyword mode, with NDCG@10 delta `0.000000` against the corresponding reference keyword mode. Both ordered-ranking hashes match the [committed December 8 fingerprints](bench/quora-exact.json).

### Final session (attempt 3)

| Engine / mode | Cached? | p50 (ms) | p95 (ms) | QPS@1 | QPS@16 | NDCG@10 | Ordered top-10 agreement and NDCG@10 delta |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| PISA control | No | 0.233911 | 0.991698 | 3,008 | 3,121 | 0.804363 | 259/1,000 · +0.000786 |
| Brain `71ad346`, scored BM25 | No | 0.407242 | 1.785458 | 1,689 | 4,421 | 0.803577 | 1,000/1,000 · 0.000000 |
| Brain `71ad346`, embedded BM25 | No | 0.423174 | 1.958245 | 1,559 | 3,715 | 0.803577 | 1,000/1,000 · 0.000000 |
| Brain `71ad346`, default keyword | No | 0.517687 | 2.206346 | 1,334 | 3,223 | 0.801589 | 410/1,000 · −0.001988 |
| Brain `71ad346`, scored keyword | No | 0.537088 | 2.144477 | 1,347 | 3,650 | 0.801589 | 410/1,000 · −0.001988 |
| Brain candidate, scored BM25 | No | 0.374596 | 1.664426 | 1,836 | 4,786 | 0.803577 | 1,000/1,000 · 0.000000 |
| Brain candidate, scored keyword (`--scored-bm25`) | No | 0.454851 | 1.875039 | 1,557 | 3,930 | 0.801589 | 410/1,000 · −0.001988 |

### Earlier sessions

| Attempt | Engine / mode | Cached? | p50 (ms) | p95 (ms) | QPS@1 | QPS@16 | NDCG@10 | Ordered top-10 agreement and NDCG@10 delta |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | PISA control | No | 0.234461 | 0.990561 | 3,006 | 2,985 | 0.804363 | 259/1,000 · +0.000786 |
| 1 | Brain `71ad346`, scored BM25 | No | 0.400701 | 1.703071 | 1,720 | 4,675 | 0.803577 | 1,000/1,000 · 0.000000 |
| 1 | Brain candidate, scored BM25 | No | 0.431565 | 1.858875 | 1,606 | 4,013 | 0.803577 | 1,000/1,000 · 0.000000 |
| 2 | PISA control | No | 0.241568 | 1.013684 | 2,928 | 2,880 | 0.804363 | 259/1,000 · +0.000786 |
| 2 | Brain `71ad346`, scored BM25 | No | 0.411950 | 1.771508 | 1,673 | 4,523 | 0.803577 | 1,000/1,000 · 0.000000 |
| 2 | Brain candidate, scored BM25 | No | 0.372125 | 1.630351 | 1,847 | 4,585 | 0.803577 | 1,000/1,000 · 0.000000 |

The December 8 reference was PISA **0.233610 ms** p50 and Brain scored BM25 **0.375530 ms** p50. Their p95 values were **0.960564/1.646451 ms**, QPS@1 was **3,053/1,830**, QPS@16 was **3,010/4,947**, and NDCG@10 was **0.804363/0.803577**, respectively. The December 8 scored BM25 result matched all 1,000 ordered top tens of the embedded BM25 reference. [December 8 raw pass summaries](bench/field-quora-scored.csv)

### Control drift

| Attempt start (MST) | PISA p50 (ms) | Delta from 0.234 ms | PISA load at serial-pass start (1/5/15 min) | PISA package temperature during serial passes | Cooldown |
| --- | ---: | ---: | --- | --- | --- |
| December 9, 10:03:32 | 0.234461 | +0.20% | 2.64 / 2.39 / 1.47 | 96–100 °C | Within band |
| December 9, 10:06:46 | 0.241568 | +3.23% | 2.93 / 3.25 / 2.03 | 98–100 °C | Within band |
| December 9, 10:07:57 | 0.233911 | −0.04% | 3.22 / 3.31 / 2.14 | 99–100 °C | Within band |

All three PISA controls were within 0.2106–0.2574 ms, so the drift rule required no cooldown. In attempt 1 the reference scored BM25 ran at five-minute load 2.61–2.62 and the candidate ran later at 3.05. For attempts 2 and 3, the plain scored runs followed PISA directly, with the candidate first in attempt 2 and the reference first in attempt 3. Five-minute load for reference/candidate was 3.22/3.22 in attempt 2 and 3.28/3.38 in attempt 3. The same frozen build and query cohort were used throughout. The three same-session PISA runs all led p50; the candidate led the reference Brain build on p50, p95, QPS@1 and QPS@16 in both adjacent comparisons.

## Calibration and design

The supplied acceptance checksum identifies a financial backtest rubric. The three registered trials and the frozen Quora test split implement its applicable study-design rules.

Candidate selection used only the 512 dev queries from the split ledger and the [registered seek variants](bench/scored-seek-experiments.md). The exact ranking and NDCG@10 matched for all variants across those queries (0.818779). Across the calibration runs, reference scored BM25 p50 ranged from 0.338 to 0.360 ms, the near seek with exponential bracketing from 0.352 to 0.393 ms, the near seek with binary search from 0.333 to 0.342 ms, and the score-only scan of exclusive ranges from 0.335 to 0.352 ms. The binary-search variant had the lowest median of the measured p50s. Its calibration QPS@16 ranged from 4,510 to 4,739, compared with 4,619 to 4,864 for the reference. The source was frozen at `dd5797d` before held-out timings.

The field profiler requested 11 keyword results over the 512 calibration queries. On the last calibration sweep, reference BM25 traversal took 338.92 ms of 349.70 ms total (96.9%) at 96 °C. The candidate took 313.94 ms of 324.53 ms total (96.7%) at 99–100 °C. Reference analysis took 2.23 ms, document ID lookup 1.44 ms, passage fetch 1.79 ms, phrase coverage 5.16 ms, and final sort 0.15 ms. Linux restricted hardware performance counters, so these measurements use the field runner's stage instrumentation. The i7-11800H exposes AVX2 and AVX-512, and the tested code is scalar. The index already stores uncompressed document IDs and exact `f32` contributions.

A seek checks the immediate next block before looking farther in the block directory. In the selected block it checks the first four posting positions and switches to binary search for a longer jump. Both operations return the same lower bound the reference would find. Cursor ordering, accumulation order, pruning bounds and the collector are preserved. The test covers adjacent positions, long jumps, full and partial blocks and the terminal sentinel. The zero-allocation traversal test still covers one term, multiple terms and queries with a missing term.

Use `brain index --scored-bm25` to build the scored snapshot and `brain find --scored-bm25 QUERY` to select it. The opt-in keeps the larger index and the speedup varies with host conditions. The default Rust keyword executor and the Python CLI keep their existing paths.

The scored snapshot measured **117,175,844 bytes** (111.75 MiB) with either binary and uses the same `scored-v1` files. The embedded snapshot measured **80,125,971 bytes** (76.41 MiB). Warm calibration search processes peaked at 47,448–47,580 KiB RSS for the reference and 47,280–47,548 KiB for the binary-seek candidate in the final calibration sweep. The seek uses the existing posting data and search scratch. These are warm in-process measurements of uncached requests.

## Paper verification

- **AgentIR: A Workload-Adaptive Cascade Retrieval Substrate for Long-Term Conversational Memory**, Aojie Yuan, Haiyue Zhang and Shahin Nazarian, May 24, 2026. The dense-channel cascade is evaluated on LongMemEval and LoCoMo using task quality. Its separate Table 5 PISA comparison uses mean top-100 latency on a Jetstream2 VM across eight BEIR datasets (NFCorpus, SciFact, ArguAna, SciDocs, FiQA, TREC-COVID, Quora and NQ). The 10.9× geometric mean compares AgentIR's eight-thread inter-query SIMD run with one-thread PISA BlockMax-WAND. Quora is 0.17 ms vs 3.49 ms in that experiment. The PISA comparison permits differences in NDCG@10 of up to 0.020 and uses different analyzers. The quality comparison does not establish ordered top-ten equality. The paper also evaluates a separate GPU backend. The CPU result cannot substantiate a single-query top-ten BM25 win at Brain's parity contract. [arXiv abstract](https://arxiv.org/abs/2605.25092) · [arXiv PDF, §§4.5, 5.6 and 5.9](https://arxiv.org/pdf/2605.25092)
- **The abc index: Exact Retrieval for Learned Sparse Representations**, Rossano Venturini, November 21, 2026. The paper verifies CPU term-at-a-time retrieval with cache-sized document blocks, Block-Max MaxScore, binary packing and graph-bisection doc-ID ordering. It runs on a Core Ultra 7 265K with MS MARCO passage vectors precomputed by CoCondenser, OS-gte, SparseUp and SPLARE. The benchmark compares learned-sparse indexes including Lucene, Qdrant, BMP and RISE, and uses RISE as its reported proxy for PISA in the learned-sparse field. The packed `f32` variant returns the exact full-precision top-k. At k=10 the `u8` variants achieve 0.9922–0.9986 recall against that reference, so their speed claims apply to quantized weights. The paper gives a CPU indexing lead and leaves Quora BM25 and Brain's ordered-ranking contract untested. [arXiv abstract](https://arxiv.org/abs/2611.28555) · [arXiv PDF, §§3, 5 and 6](https://arxiv.org/pdf/2611.28555)

## Next measurement

Prototype packed document gaps within the existing 128-posting blocks. Keep block-end IDs, original posting order and the exact `f32` scores. Decode a packed block once per cursor visit using a stack buffer, then reuse that buffer across seeks within the block. Count decoded blocks and posting probes on the calibration queries to see whether the smaller working set pays for decode work. Freeze a winner before running the rank fingerprint gate and the paired PISA control.

## Reproduce

Extract the original BEIR Quora archive under `$DATA/quora`. The field runner reconstructs `q1000.json` when needed and verifies it and the corpus against the committed hashes. Build `field` and `evaluate` in release mode at `71ad346`, and `field` at `dd5797d`. Point `REF_FIELD`, `CAND_FIELD`, and `EVALUATE` to the resulting executables. Set `SENSOR` to the CPU package's `temp1_input` and use new output directories for each control session. The field runner and PISA adapter are identical to the December 8 versions. These runs used CPython 3.12.3 and NumPy 2.5.5 with the original PISA pin. [BEIR Quora archive](https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/quora.zip) · [Field requirements](bench/field-requirements.txt)

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 NUMBA_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
export IR_DATASETS_HOME="$WORK/ir-datasets"
field() {
  taskset -c 2,5,10,13 python3 bench/field.py --data "$DATA" --work "$WORK" \
    --evaluate "$EVALUATE" --temperature "$SENSOR" --cutoffs 10 --build-runs 1 "$@"
}
reference() {
  field --field "$REF_FIELD" --brain-version 71ad346 --output "$REF_OUT" --engines "$@"
}
candidate() {
  field --field "$CAND_FIELD" --brain-version dd5797d --output "$CAND_OUT" --engines "$@"
}
reference pisa
candidate brain-bm25-scored
reference brain-bm25-scored
reference brain-scored
candidate brain-scored
reference brain-bm25 brain
python3 bench/check_exact.py "$WORK/quora-input" "$REF_OUT" "$CAND_OUT" \
  --reference-suffix=-scored --candidate-suffix=-scored --expected bench/quora-exact.json
```

Pass `$DATA` to the parity command when it already includes the original `q1000.json`. The checker removes self matches with the same normalization as the field harness, compares the two runs, and checks both ranking fingerprints against the committed reference.
