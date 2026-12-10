# Exact dynamic BM25 pruning on BEIR Quora

December 9, 2026, Intel Core i7-11800H. The optional pruned reader reproduced the frozen **1,000/1,000 ordered top tens** and matched every score bit at depths **11 and 32** against the embedded and unflagged scored readers. The 522,931-passage Brain index used **107,658,660 bytes** and returned **0.803577 NDCG@10**.

The release build also compared the unflagged embedded scorer at normal top-11 depth with the same scorer returning all matches. With a 522,931-result pool, its collector keeps the initial cutoff. The all-matches result agreed on the top-11 IDs for **951/1,000** queries and on those IDs and score bits for **873/1,000**. Changing the cutoff can change the order of floating-point additions. The frozen fingerprint and depth-specific score checks use the standard retrieval depths.

## Pruning

In the Rust CLI, `brain find --prune-bm25 QUERY` opens the scored snapshot built by `brain index --scored-bm25`. The reader derives per-term and per-block maxima from the stored BM25 scores at open. The bound tables use one 32-bit float per term and per block in each segment.

The executor extends block-max WAND because its existing cursor order determines the order of floating-point additions for documents matching several terms. A term maximum at or below the collector cutoff can skip postings up to the next competing cursor. A low block maximum can skip part of that range. Once cursors meet, the existing WAND pivot, bounds, and addition order govern scoring. Within a segment, the collector visits documents in ascending document ID order, so a later document tied at the cutoff cannot displace an earlier document. The reader supports both scored snapshot formats.

## Paired timing

The December 9 trio began at **22:50 MST** and used CPUs 5, 6, 13 and 14 for both engines. Five-minute load across the serial passes was **5.72–6.22**. All three PISA controls were within the registered 0.2106–0.2574 ms serial p50 band. The shared benchmark lock deferred the first attempt.

| Engine | p50 ms | p95 ms | p99 ms | QPS@16 | NDCG@10 | Index bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Brain pruned BM25 | 0.367017 | 1.640347 | 2.667072 | 4,557 | 0.803577 | 107,658,660 |
| PISA | 0.224051 | 0.946745 | 1.438151 | 3,344 | 0.804363 | 80,047,798 |

The table reports medians of the three pairs. PISA had lower serial p50 in all three pairs. The median paired Brain/PISA p50 ratio was **1.622**. Brain had higher QPS@16 in all three pairs, and its median throughput was **36.3% higher**. Index construction and reader initialization are outside the query timer. [Per-pass metrics and host telemetry](bench/field-quora-pruned.csv)

The follow-up trio with the flag off had a median Brain p50 of 0.415308 ms and 3,945 QPS@16. Its PISA controls ranged from 0.260900 to 0.292563 ms, all outside the band. That trio remains unverified, so the effect of enabling the flag is unchecked. [Paired summaries](bench/quora-pruning-verification.json)

## Verification

The Rust suite passed 26 tests, including the Linux `strace` check and the Python/Rust CLI parity integration. New cases cover a low-max term that contributes to a top-ten overlap, single-term block skips, and the tie at rank ten. The Python suite passed 207 tests, including parity through the Rust CLI flag. [Quora verification](bench/quora-pruning-verification.json) · [Frozen ranking fingerprints](bench/quora-exact.json)

The requested sibling worktree path was read-only. The branch was checked out at `/tmp/brain-speed-7` from `dcf8676`. The first test build and PISA environment briefly overlapped at about 1.05 GiB. Removing the temporary PISA environment brought the job back under its 1 GB budget. The XPS reported 98–99 GB free during test setup.

## Reproduce

Run the parity check from the checkout against the original extracted fixture. When the XPS load permits, run the paired command with the same input. The harness checks the split and ranking fingerprints, verifies score bits, pins both engines to lane B, and records telemetry with the timings.

```sh
PATH="$HOME/.cargo/bin:$PATH" python3 bench/quora_pairs.py /tmp/brain-speed-5-run/data --prune-bm25 --parity-only --full-depth
PATH="$HOME/.cargo/bin:$PATH" env -u BRAIN_BENCH_SHARED_HOST uv run bench/quora_pairs.py /tmp/brain-speed-5-run/data --prune-bm25
```
