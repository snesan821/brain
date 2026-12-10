# Four-lane score filtering on BEIR Quora

December 9, 2026 · XPS, Intel Core i7-11800H · Rust scored BM25

**Single-query p50 fell 1.74%, from 0.358142 to 0.351919 ms. P99 fell 2.56%, from 2.648333 to 2.580446 ms.** The SIMD build was faster at both percentiles in each of five interleaved pairs.

**All 1,000 held-out queries returned identical passage IDs and score bits at depths 11 and 32.** The normalized top ten matched the frozen ranking fingerprint and scored **0.803577 NDCG@10**. The comparison used the release engine from `dcf8676`, the new release binary with the flag off, and the same binary with the flag on.

## Technique

`brain find --scored-bm25 --simd-scores QUERY` enables the filter on an existing scored snapshot. The default is off. For a single-term query, or a range in which only one term can contribute, the reader compares four stored `f32` scores with the current collector cutoff. On x86-64 it uses an unaligned SSE load, comparison and lane mask. Other architectures use four portable comparisons.

An empty mask consumes four rejected postings. A nonempty mask advances to the first qualifying lane. The reader offers that document in the original order and checks the cutoff again. Compaction can **lower** the cutoff, so retaining the original mask for later lanes could lose an eligible score. A group that would cross the next competing document runs through the scalar loop. Both readers use the same posting bytes, block bounds, multi-term additions and tie breaker.

On the 512 calibration queries at depth 11, the reader performed 17,211 four-score comparisons. Of those, 9,618 rejected all four lanes. In total, 42,347 postings advanced past the per-posting scalar cutoff check. A separate untimed build counted each mask, each zero mask and `min(mask.trailing_zeros(), 4)` at the comparison site. Its ordered IDs and score bits matched the reference on all 512 queries.

## Correctness

The reference writer indexed the 522,931 frozen Quora passages into one segment. Both binaries opened that same 107,658,660-byte snapshot. The scored sidecar SHA-256 was `a98fd80c559ec8beb66b32b57be8fa9a025d4de7848407347cbd1a362cadc1eb`. The reference also agreed with the embedded Tantivy reader at both depths. The replay checked the original corpus checksum and the ordered query ledger. [Split definition](SPLITS.md)

| Output compared across all three runs | Queries identical | SHA-256 |
| --- | ---: | --- |
| Ordered passage IDs and raw score bits, depth 11 | 1,000/1,000 | `c26e62929d360924a94365363b5cd33bd353d79a16f7f392a3a1bf90dbebc414` |
| Ordered passage IDs and raw score bits, depth 32 | 1,000/1,000 | `37bba1e82c349a00bdb8bd43bc3854f770ccf5f3be1a3509c2642f891cfdeb9a` |
| Ordered top ten after excluding self and duplicate IDs | 1,000/1,000 | `47a129733218f646782d6b0d98278120188d6a7df9c3f11b19ae6f76f2325e42` |

The depth hashes cover compact JSON arrays of integer pairs `[passage_id, score.to_bits()]` in query order. The top-ten hash uses the repository's existing normalized ranking format. [Frozen ranking](bench/quora-exact.json)

## Latency

The initial five-minute load was 23.51. All ten timed passes ran in a later quiet window. Recorded gate, start and end readings ranged from 7.27 to 7.47. A same-session PISA ranking is unchecked. [Pass summaries and host readings](bench/quora-simd-scores.json)

| Pair | Run order | Old p50 ms | SIMD p50 ms | Old p99 ms | SIMD p99 ms | Five-minute load |
| ---: | --- | ---: | ---: | ---: | ---: | --- |
| 1 | old → SIMD | 0.346192 | 0.340163 | 2.543770 | 2.537772 | 7.36–7.47 |
| 2 | SIMD → old | 0.358142 | 0.352370 | 2.648333 | 2.593215 | 7.36 |
| 3 | old → SIMD | 0.349957 | 0.349586 | 2.605620 | 2.531973 | 7.36 |
| 4 | SIMD → old | 0.371855 | 0.357097 | 2.813571 | 2.608369 | 7.27–7.36 |
| 5 | old → SIMD | 0.375832 | 0.351919 | 2.835085 | 2.580446 | 7.27 |
| **Median** | | **0.358142** | **0.351919** | **2.648333** | **2.580446** | |

The timing harness warms each binary on the full split, then times one serial pass at depth 11. Five pairs alternate AB, BA, AB, BA, AB on CPU lane 5,6,13,14. The summary is the median of five per-pass p50s and five per-pass p99s for each binary. The harness shares the host benchmark lock, reads the five-minute load before each launch, then checks it again before, during and after the timed pass. A reading of 8 or higher aborts the run. Index opening, output serialization and quality scoring are outside the query timer.

## Reproduce

The reference commit `1de46f5` adds the replay command to `dcf8676`. Its engine, dependencies and build profile match `dcf8676`. The old and new executables used for this run had SHA-256 digests `ef0eadcf8b88d4d18942bd51cb2a5feff0c9eb526780a640bee72f6b850ac4af` and `40b6c0ef5e3de65f0b67f1ced3cc02ae16f5065719a1a83951c16deb43768b7a` respectively.

From the repository root on the XPS, set `data` to the parent of the extracted BEIR `quora/` directory. The following builds both executables and checks parity without timing queries.

```sh
set -eu
export PATH="$HOME/.cargo/bin:$PATH"
data=/tmp/brain-speed-5-run/data
run=$(mktemp -d)
export CARGO_TARGET_DIR="$run/target"
mkdir "$run/reference"
git archive 1de46f5 | tar -x -C "$run/reference"
cargo build --locked --release --manifest-path "$run/reference/rust/Cargo.toml" --example evaluate --example field
cp "$CARGO_TARGET_DIR/release/examples/evaluate" "$run/old"
"$run/old" keyword "$data/quora/corpus.jsonl" "$run/index"
"$CARGO_TARGET_DIR/release/examples/field" build-scored "$run/index"
cargo build --locked --release --manifest-path rust/Cargo.toml --example evaluate
cp "$CARGO_TARGET_DIR/release/examples/evaluate" "$run/new"
taskset -c 5,6,13,14 python3 bench/scored_ab.py "$data" "$run/index" "$run/old" "$run/new"
```

Append `--timing` to the last command for the load-gated A/B comparison. [Replay driver](bench/scored_ab.py)

## Verification

The release binaries ran on the XPS. All **25 Rust tests** and **207 Python tests** passed. The Rust suite required a successful Linux strace check. Gitleaks reported zero findings in the branch diff. Coverage includes cutoff decreases within a group, ties, fences, partial blocks, legacy scored snapshots, two-segment merging, allocation-free traversal and CLI parity on the demo and generated 10,000-note corpora.

The XPS reported 97–98 GB free at disk checkpoints. During the generated 10,000-note check, the worktree, private build scratch and temporary test fixture together occupied about 863 MiB.

## Assumptions

This round used the Quora-specific correctness and latency criteria. The supplied acceptance file, SHA-256 `6c33cb02de99b17c6cc56b3e23bf9d47a6be1c872583f469abc9f22e4a065faf`, describes a separate LongMemEval and LoCoMo benchmark. That benchmark's acceptance status is unchecked here.
