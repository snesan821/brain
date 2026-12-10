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

## Packed document blocks

Registered December 9, 2026 before calibration. Use the same calibration
split, exact BM25 scores, reference ranking and PISA drift band as above.
Keep the first exact variant with the lowest median serial p50 on calibration.
Use lane 5,6,13,14 for every timing and treat shared-host results as provisional.

1. Encode each full 128-document block with BitPacker4x sorted deltas from
   the previous block end (zero for the first block). Store partial blocks
   as little-endian document IDs. Keep a decoded block per cursor, separate
   from shallow WAND bounds, and decode only when seeking into that block.
2. With the same packed layout, use SIMD lower-bound search in a decoded
   block after a miss among its first four positions. Check groups of eight
   unsigned IDs with AVX2 on supported x86 hosts and use scalar binary
   search elsewhere.
3. Use the same layout as variant 1 and replace the multi-term pivot scan
   for exactly two present terms with a merge of their exclusive ranges
   and intersections. Preserve document order, block maxima and collector
   updates, and switch to seeking intersections once both individual upper
   bounds fall below the threshold.

Freeze the selected source before the test split. Compare three engine
pairs in PISA/Brain, Brain/PISA, PISA/Brain order. Each engine warms once
and runs three serial passes and three passes each with 8 and 16 clients.

## Direct document-rank lookup

Registered December 9, 2026 before measuring this strategy or running any
candidate on the test split. The dev cohort has 511 queries with at least
three analyzed terms. A two-term specialization has limited coverage, so
also test one independent strategy that can accelerate multi-term pivots.

Start with packed variant 1. At segment open, build a rank directory for
each term with at least 512 postings and density of at least 1/64 of
segment documents. Each group of 64 document IDs stores a presence bitmap
and the posting count before the group. On a seek past the first four
positions, derive the posting ordinal from the prefix and a population
count. Use it for block selection on long shallow seeks as well. Keep
the original WAND comparisons and accumulation order. Include the
additional resident directory bytes and preparation cost in the report.

Compare the three packed variants and this strategy on the same 512 dev
queries. Run three sweeps in rotating order, using the median of the three
dev p50s for selection and rejecting any variant that changes an ordered
top ten. Break ties by registration order. Freeze the winner before the
held-out pairs. If a frozen trio has an out-of-band PISA control, retain
all three pairs and repeat the whole trio after a ten-minute cooldown, up
to three further trios within the time cap. Report every attempt.
