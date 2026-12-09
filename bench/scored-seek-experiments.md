# Scored BM25 seek experiments

Registered December 9, 2026 before timing the candidates. The reference is
the scored BM25 executor at `71ad346`. The test split and timing protocol
are defined in [SPLITS.md](../SPLITS.md). Use only the 512 calibration
queries to select a candidate. Freeze the source before running the
1,000-query test split.

1. Check the first document in the selected postings block before searching
   it. Try up to four adjacent postings with one unrolled four-document
   check, then retain exponential bracketing and binary search. Skip the
   exponential block search if the next block already covers the target.
2. Keep the first-document and next-block checks from variant 1. Replace
   exponential bracketing inside a postings block with binary search over
   the remainder of the block, only after the four-document check fails.
3. Start with variant 2. For an exclusive run, find the fence once per
   postings block with binary search when it lies inside the block. Scan the
   bounded range of scores in order and load a document ID only when its
   score can enter the collector. Stop in the same position if an offer
   raises the cutoff past the block bound.

All variants use the existing 128-posting blocks, bounds, cursor order,
floating-point contributions, and collector. Prefer the lowest calibration
median p50 among candidates with exact ranking agreement and compare its
p95 and throughput. Beating PISA requires a lower uncached p50, 1,000 identical
ordered top tens, NDCG@10 within 0.005 of the reference, and a same-session PISA
control within 0.2106–0.2574 ms. Compare uncached retrieval at top ten after
removing self matches. PISA uses the pinned field adapter and parameters.
