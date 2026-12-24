# Exact BM25 search on BEIR Quora

On December 11, 2026, Brain's warm serial median fell **14.1%**, from 0.304121 to **0.261343 ms** on a laptop with an Intel i7-11800H. PISA won all three serial comparisons at **0.229179 ms**. Brain won all three throughput comparisons, serving **7,265 queries/s** at 16 clients, 2.18 times PISA's rate. The remaining median gap is **32.2 µs**.

The pruned reader trades memory and startup time for faster repeated searches. It uses **10.53 MiB** more document IDs on this corpus. With one query per fresh benchmark process, median elapsed time increased from **13.55 to 21.94 ms**.

## Paired measurements

Each row uses the median of three pair-level medians. The controls ran alongside the corresponding Brain build. The baseline uses the same pruned BM25 and SIMD flags as the optimized reader.

| Release build or control | p50 ms | p95 ms | p99 ms | Queries/s at 16 clients | nDCG@10 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Brain baseline `e9fa28e` | 0.304121 | 1.300845 | 2.202581 | 5,730 | 0.803577 |
| PISA with baseline | 0.226783 | 0.958207 | 1.460150 | 3,299 | 0.804363 |
| Brain optimized `ffa6482` | 0.261343 | 1.049850 | 1.722932 | 7,265 | 0.803577 |
| PISA with optimized reader | 0.229179 | 0.976936 | 1.493320 | 3,328 | 0.804363 |

Brain's p95 fell 19.3%, p99 fell 21.8%, and throughput rose 26.8%. The median gap to the paired control narrowed by 58.4%. The [previous release measurements](bench/quora-pruned-simd-verification.json) on a different CPU set were 0.298920 ms for Brain and 0.226787 ms for PISA.

| Reader | First engine | Brain p50 ms | PISA p50 ms | Brain queries/s | PISA queries/s | Five-minute load |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Baseline | PISA | 0.283567 | 0.216537 | 5,957 | 3,299 | 2.35–2.40 |
| Baseline | Brain | 0.324573 | 0.226938 | 5,218 | 3,237 | 2.33–2.34 |
| Baseline | PISA | 0.304121 | 0.226783 | 5,730 | 3,332 | 2.28–2.32 |
| Optimized | PISA | 0.257858 | 0.228942 | 7,574 | 3,335 | 2.72–2.82 |
| Optimized | Brain | 0.266389 | 0.231301 | 7,265 | 3,269 | 2.78–2.81 |
| Optimized | PISA | 0.261343 | 0.229179 | 7,236 | 3,328 | 2.75–2.76 |

The registered PISA p50 band was 0.2106–0.2574 ms. The first baseline trio exceeded it at 0.336114, 0.263205 and 0.271418 ms. The harness kept all three records and repeated the entire trio after ten minutes. All six pairs shown above qualified. The [baseline passes](research/brain-speed-9/baseline.csv) include both attempts. The [optimized passes](research/brain-speed-9/candidate.csv) include the single qualifying attempt. Both files include 1, 8 and 16 clients, temperatures and loads.

## Why the reader is faster

[Elastic's block-max MAXSCORE discussion](https://www.elastic.co/search-labs/blog/more-skipping-with-bm-maxscore) (December 6, 2023) describes separating terms that can generate candidates from terms needed only for scoring. [Venturini's abc index](https://arxiv.org/abs/2611.28555) (November 21, 2026) combines block maxima, term-at-a-time evaluation, packing and document reordering for learned sparse retrieval. Brain's reference has an additional constraint. Changing the order of floating-point additions or the timing of collector updates can change a score bit or the order of tied passages.

The [scored reader](rust/src/fast/scored.rs) reuses work within a single document-ordered WAND traversal. The heads before the pivot have a combined maximum at or below the cutoff. Brain remembers their summed term maxima, ordered sum of block bounds, earliest block end and rightmost strongest term. If a block rejection moves the pivot or a later tied head to the right, the earlier heads stay in order and the collector has received no offer. Their sums remain valid. Crossing a block end refreshes the shallow bounds. Moving an earlier head, aligning the lists or scoring a candidate restarts the prefix scan.

The pruned reader decodes IDs once into an array indexed by the same ordinals as the stored scores. A rejected candidate must move forward, so the reader probes its next four IDs together. Longer jumps use dense bitmap ranks or a bounded scan followed by binary search. Dense ranks use hardware population counts when available. Ordinary scored readers still decode packed blocks on demand. Neither path stores query answers.

An untimed depth-11 replay of the [512 calibration queries](SPLITS.md) found 3,964,565 block rejections. **3,531,269** retained the prefix, avoiding **9,040,358** repeated head visits. **3,749,605** skips landed within the four-ID probe. Five alternating release comparisons on calibration gave **0.284934 vs 0.248946 ms** p50 and **2.524295 vs 1.943230 ms** p99. [Calibration passes](research/brain-speed-9/calibration.csv) and [operation counts and fingerprints](research/brain-speed-9/verification.json)

The main remaining opportunity is alignment. Of 2,695,649 alignment seeks, 1,734,983 missed the pivot. A miss moves an earlier head, invalidating the prefix. Further work could test whether the unchanged portion before that head can be retained without extra work on the common rejection path.

## Memory and first query

The 522,931-passage snapshot still occupies 107,658,660 bytes on disk. The baseline retained 1,436,535 IDs for 52 dense terms. Retaining all 4,197,102 IDs costs 16,788,408 bytes, an increase of 11,042,268 bytes per open pruned reader. The increase scales with the number of previously uncached postings.

The [first-query check](research/brain-speed-9/first-query.csv) alternated ten pairs of fresh `evaluate scored-replay` processes after one warm-up pair. Each used the same scored snapshot and first calibration query at depth 11. The timer included process startup, index opening, retrieval, output and exit. The OS page cache stayed warm. This check uses the Rust benchmark executable and measures a different workload from resident retrieval.

## Accuracy and reproducibility

Both releases matched the embedded reader's ordered IDs and float32 score bits on **1,000/1,000 queries at each of depths 11 and 32**. They also matched each other and the [frozen score digests](bench/quora-simd-scores.json). Removing self-matches reproduced every [reference top ten](bench/quora-exact.json). Brain retained nDCG@10 of 0.8035769573. PISA kept its own [control fingerprint](bench/quora-pruning-verification.json) and nDCG@10 of 0.8043631933 across all pairs. The adapters use different scoring implementations.

Each engine warmed once on the frozen test split, then made three passes per client count in the same order. Serial measurements cover a single in-process search with the reader already open. Brain analyzes raw query text. The pinned Python PISA adapter passes encoded terms to its one-thread block-max MAXSCORE retriever. Each search requests 11 results before self-removal. Throughput uses wall time across all clients sharing CPUs 3, 4, 11 and 12. The load gate was active throughout.

Set `DATA` to the parent of the original BEIR `quora/` directory. The harness verifies input hashes, split membership and order. Use the same harness for both releases, passing each release's own prebuilt `field` and `evaluate` executables. The example builds the checked-out release.

```sh
export PATH="$HOME/.cargo/bin:$PATH"
cargo build --locked --release --manifest-path rust/Cargo.toml --example field --example evaluate
BIN=rust/target/release/examples
taskset -c 3,4,11,12 env -u BRAIN_BENCH_SHARED_HOST uv run bench/quora_pairs.py "$DATA" \
  --field "$BIN/field" --evaluate "$BIN/evaluate" --prune-bm25 --simd-scores
```

The baseline passed 28 Rust and 208 Python tests. The optimized checkout passed **29 Rust and 209 Python tests**, including mixed posting densities, repeated terms, ties, allocation checks, CLI parity and MCP. Cargo uses the manifest under `rust/`. Install the Python test and MCP extras before running the suites.

```sh
uv sync --extra test --extra mcp
(cd rust && cargo test) && uv run pytest -q
```
