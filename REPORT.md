# Exact BM25 retrieval on BEIR Quora

On December 9, 2026, the pruned SIMD reader returned the same ordered passage IDs and float32 score bits as embedded BM25 for all 1,000 frozen queries at both depths, 11 and 32. After removing the query's own passage, the ordered top tens match the frozen fingerprint and score **0.803577 NDCG@10**. The scored snapshot contains 522,931 passages and occupies 107,658,660 bytes.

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

## Reproduce

From the checkout, supply the directory containing the frozen `quora/corpus.jsonl` and qrels. The first command checks IDs, score bits and top-ten quality. The second uses the pinned PISA adapter, CPUs 5, 6, 13 and 14, and three counterbalanced engine pairs. The registered PISA serial p50 band is 0.2106–0.2574 ms.

```sh
PATH="$HOME/.cargo/bin:$PATH" python3 bench/quora_pairs.py "$DATA" --prune-bm25 --simd-scores --parity-only
PATH="$HOME/.cargo/bin:$PATH" env -u BRAIN_BENCH_SHARED_HOST uv run bench/quora_pairs.py "$DATA" --prune-bm25 --simd-scores
```

For the Rust CLI, build the scored snapshot with `brain index --scored-bm25`, then run `brain find --prune-bm25 --simd-scores QUERY`. The frozen experiment measures warm BM25 retrieval with index loading outside the query timer.

## Verification

The optimized reader passed 28 Rust tests and 208 Python tests, including the Rust/Python CLI integration and the MCP tests. Both the merged and optimized readers passed the untimed held-out comparison against the embedded and scalar scored readers. The optimized reader also reproduced the independent depth-specific SHA-256 digests of all ordered (ID, score-bit) pairs from the SIMD benchmark. [Exact ranking and score fingerprints](bench/quora-pruned-simd-verification.json)
