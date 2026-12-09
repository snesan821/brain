# BEIR Quora evaluation splits

The corpus has 522,931 passages. Use the original `db-speed-1` data directory,
including `q1000.json` and `quora/`. Input SHA-256 checksums are in
[`bench/quora_splits.py`](bench/quora_splits.py). Keep datasets and query text
outside git.

| Split | Queries | Selection |
| --- | ---: | --- |
| Calibration | 512 | Positive dev qrels, excluding held-out IDs and normalized texts. Sort IDs numerically, shuffle with Python `random.Random(43)`, take the first 512. |
| Held-out | 1,000 | Positive test qrels. Sort IDs numerically, shuffle with Python `random.Random(42)`, take the first 1,000. Verify exact equality with the original `q1000.json`. |

The [committed ledger](bench/quora-splits.json) pins ordered IDs and SHA-256
fingerprints of query text after Unicode NFKC normalization, case folding,
and tokenization into letter and number runs. The guard checks both ID and
text overlap. The calibration runner reads only calibration queries for
retrieval and scoring. Use calibration alone for choosing index parameters,
analyzers, candidate counts, and fusion weights. Freeze configurations before
held-out evaluation. Do not cache completed query rankings.

Follow the original latency harness. In a single warm process, execute one
warm-up pass over all 1,000 queries and score that pass once, removing query
self-matches before calculating NDCG@10 and Recall@10. Then time three
serial passes in the original query order with the same nearest-rank selection
as the original harness (rounded zero-based percentile index). Time the
retrieval call, including query encoding in hybrid mode, and exclude one-time
index loading and quality scoring. Record all three Linux load averages at the
start and end of each pass. Run only with five-minute load below 8 and without
another timing job. Report the median across the three runs for each percentile.
