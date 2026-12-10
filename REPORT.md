# Exact BM25 retrieval on BEIR Quora

On December 9, 2026, Brain reached **0.299 ms serial p50** on the XPS. PISA reached **0.227 ms**. The gap fell from 0.143 ms in the earlier pruning benchmark to **0.072 ms** in this run, a 49.5% reduction across sessions. PISA retained the serial lead in all three pairs. Brain delivered **5,918 queries/s at 16 clients**, 77.9% more than PISA. [Earlier pruning benchmark](bench/quora-pruning-verification.json)

## Paired release results

| Engine | p50 ms | p95 ms | p99 ms | QPS at 16 clients | NDCG@10 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Brain pruned BM25 with SIMD | 0.298920 | 1.302114 | 2.153835 | 5,918 | 0.803577 |
| PISA | 0.226787 | 0.949931 | 1.492907 | 3,327 | 0.804363 |

The three counterbalanced pairs began at 23:49 MST, with both engines pinned to CPUs 5, 6, 13 and 14. Five-minute load across measured serial passes ranged from 7.13 to 7.79. All three PISA p50 controls (0.234715, 0.226787 and 0.222877 ms) fell inside the registered band. Each table entry is the median of the three pair-level medians. [Per-pass timings and host telemetry](bench/field-quora-pruned-simd.csv)

The Brain snapshot contains 522,931 passages and occupies 107,658,660 bytes. For every frozen query, the release build matched the embedded reader's ordered passage IDs and float32 score bits at both depths. Removing the query's own passage reproduced all 1,000 frozen top tens. The PISA top-ten fingerprint also matched its earlier control in every pair.

## Query profile

An untimed replay of the 512 calibration queries at depth 11 compared the combined reader at `f077d70` with the optimized reader at `98b7588`. Counters covered each segment's retrieval call, excluding index construction and reader initialization. Hardware performance counters were restricted on this XPS.

| Operations over 512 queries | Combined reader | Optimized reader |
| --- | ---: | ---: |
| Query-time document block decodes | 474,318 | 37,069 |
| Decodes for terms with rank directories | 437,249 | 0 |
| Cursor accesses to check or advance a pivot's shallow bound | 21,895,562 | 711,332 |
| WAND pivot iterations | 6,220,827 | 6,220,827 |
| Collector offers | 80,855 | 80,855 |
| Collector partitions during offers | 6,588 | 6,588 |

Dense posting lists already have a bitmap that maps a document ID to its posting ordinal. The pruned reader retains the IDs decoded while building that bitmap. A seek reads the ID at the ordinal directly and respects the current posting and shallow block positions. On this snapshot, 52 dense lists retain 1,436,535 IDs for **5,746,140 bytes** of additional ID storage per open pruned reader. The rest of the postings continue to decode on demand.

The WAND loop keeps each current block end and score bound with its sorted head. It still checks the heads and sums bounds in the original order. It follows a head to its cursor only when the target crosses the cached block end during that scan. SIMD filters groups of four stored scores inside eligible single-term ranges and rechecks the cutoff after each collector offer. All 512 calibration result lists also matched bit for bit. [Per-query operation counts](bench/quora-pruned-simd-profile.csv)

## Calibration comparisons

Five alternating pairs on the 512 calibration queries isolated the effect of the query-path changes. Median p50 fell from 0.332038 ms for pruning plus SIMD alone to 0.281844 ms with retained dense IDs and cached bounds (15.1%). Median p95 fell from 1.546265 to 1.310234 ms. These auxiliary replays used identical optimized compiler settings for both readers and checked every ordered ID and score bit.

Three further calibration experiments tested the remaining seeks. Reading the successor from a 64-document bitmap gave 0.300511 ms p50 against a 0.298938 ms control. Extending rank directories to terms at densities of 1/128 and 1/256 gave 0.291629 and 0.293138 ms against 0.284343 ms. Storing posting ordinals every 256 or 1,024 documents for medium-frequency terms gave 0.314994 and 0.318961 ms against 0.283971 ms. Each comparison preserved exact calibration results. The release retains the original 1/64 density threshold and reads the successor from the dense ID array. [Calibration passes in run order](bench/quora-pruned-simd-calibration.csv)

## Reproduce

From the checkout, supply the directory containing the frozen `quora/corpus.jsonl` and qrels. The first command checks IDs, score bits and top-ten quality. The second uses the pinned PISA adapter, CPUs 5, 6, 13 and 14, and three counterbalanced engine pairs. The registered PISA serial p50 band is 0.2106–0.2574 ms.

```sh
PATH="$HOME/.cargo/bin:$PATH" python3 bench/quora_pairs.py "$DATA" --prune-bm25 --simd-scores --parity-only
PATH="$HOME/.cargo/bin:$PATH" env -u BRAIN_BENCH_SHARED_HOST uv run bench/quora_pairs.py "$DATA" --prune-bm25 --simd-scores
```

For the Rust CLI, build the scored snapshot with `brain index --scored-bm25`, then run `brain find --prune-bm25 --simd-scores QUERY`. The frozen experiment measures warm BM25 retrieval with index loading outside the query timer.

## Verification

The optimized reader passed 28 Rust tests and 208 Python tests, including the Rust/Python CLI integration and the MCP tests. Both the merged and optimized readers passed the untimed held-out comparison against the embedded and scalar scored readers. The optimized reader also reproduced the independent depth-specific SHA-256 digests of all ordered (ID, score-bit) pairs from the SIMD benchmark. [Exact ranking and score fingerprints](bench/quora-pruned-simd-verification.json)

This experiment covers exact lexical retrieval on the frozen BEIR Quora split. The separate LongMemEval and LoCoMo agent-memory acceptance criteria remain unchecked here.
