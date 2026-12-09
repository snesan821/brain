# Brain embedded search benchmark

**Verdict.** Brain hybrid beat the recorded Elasticsearch result on both
latency and ranking quality. Brain keyword met all three numeric targets
and was **7.0× faster at p50** and **3.8× faster at p95**, with **0.001431 less
NDCG@10** than Elasticsearch. Hybrid was **5.4× faster at p50** and **3.1×
faster at p95**, with **0.029105 more NDCG@10**.

| Quora test configuration | p50 ms | p95 ms | NDCG@10 | Recall@10 |
| --- | ---: | ---: | ---: | ---: |
| Elasticsearch BM25, Dec 6–7, 2026 | 5.3 | 9.7 | 0.803020 | 0.894948 |
| Brain Rust keyword, Dec 8, 2026 | 0.757032 | 2.559824 | 0.801589 | 0.895364 |
| Brain Rust hybrid, Dec 8, 2026 | 0.986979 | 3.121925 | 0.832125 | 0.907356 |

The keyword thresholds were 5.3 ms p50, 9.7 ms p95, and 0.80 NDCG@10. The
hybrid thresholds were 10 ms p50 and above 0.80 NDCG@10. Relative to the
previous in-process Brain configurations, keyword improved from 22.1 ms p50
and 0.639 NDCG@10, and hybrid improved from 84.4 ms p50 and 0.743 NDCG@10.

Each new mode scored the same 1,000 held-out queries on 522,931 passages once.
Each timing value is the median of three 1,000-query passes. Five-minute
load at the start of the keyword passes was **2.54 / 2.54 / 2.52**. For hybrid
it was **3.54 / 3.54 / 3.53**. The timed interval covers warm in-process
retrieval through ranked passage IDs, including hybrid query encoding.
A fresh CLI invocation also opens the index and model as applicable, then
fetches citations and writes the output. The recorded Elasticsearch
comparison includes network round trips and used a different host load.
[All engines and timing passes](bench/RESULTS-speed-1.md) ·
[Chart](bench/speed-1-1080x1350.png)

## Recall

The rerun used the same pinned LoCoMo and LongMemEval-S inputs, original
passage boundaries, history isolation, eligibility rules, and session-level
scoring as the December 6, 2026 brain-bench-1 report. It evaluated the first
15 ranked passages per question and deduplicated sessions in rank order. The
Rust hybrid rerun encoded passage text with the pinned Potion weights.

| Dataset | Config | Scored | Recall@5 | Recall@10 |
| --- | --- | ---: | ---: | ---: |
| LoCoMo | Previous Brain hybrid | 1,533 | 82.04% | 91.60% |
| LoCoMo | Previous plain BM25 | 1,533 | 82.69% | 90.82% |
| LoCoMo | Rust keyword | 1,533 | 83.66% | 91.55% |
| LoCoMo | Rust hybrid | 1,533 | 84.75% | 92.07% |
| LongMemEval-S | Previous Brain hybrid | 470 | 89.75% | 95.66% |
| LongMemEval-S | Previous plain BM25 | 470 | 91.55% | 95.48% |
| LongMemEval-S | Rust keyword | 470 | 90.84% | 94.67% |
| LongMemEval-S | Rust hybrid | 470 | 93.37% | 96.41% |

Rust hybrid improved both recall cutoffs on both datasets. Rust keyword
gave up 0.05 percentage points at rank 10 on LoCoMo and 0.99 points on
LongMemEval-S compared with previous Brain hybrid.
[Unrounded recall and Quora metrics](bench/metrics-speed-1.json)

## Search design and calibration

Rust's embedded paths use a memory-mapped Tantivy inverted index with
compressed postings and block-max WAND disjunctions. The analyzer uses Unicode
word boundaries, English stop words and stemming, then scores with BM25.
Keyword adds a low-weight adjacent-term boost to the top 24 BM25 candidates.
The default Rust and Python FTS5 commands continue to use the shared SQLite
schema and ranking.

The hybrid path uses float16 Potion vectors in USearch HNSW. It considers top
candidates from both rankers and combines normalized BM25 with cosine
similarity, including cosine scores for lexical-only candidates. The
calibration-selected weights are 0.32 lexical and 0.68 dense.
[Pinned Potion checkpoint, March 27, 2026](https://huggingface.co/minishlab/potion-base-8M/commit/bf8b056651a2c21b8d2565580b8569da283cab23)

| Quora calibration configuration | NDCG@10 |
| --- | ---: |
| Embedded BM25 | 0.818779 |
| Best unordered term-overlap boost tested | 0.818179 |
| Selected keyword bigram boost | 0.820712 |
| Hybrid, 0.45 dense weight | 0.848131 |
| Selected hybrid, 0.68 dense weight | 0.854151 |

The committed 512-query dev split was used for calibration. The configurations
were frozen before any held-out retrieval.
[Split rules and leak guard](SPLITS.md) · [Frozen parameters](bench/config-speed-1.json)

## Memory and scale

The 522,931-passage run used a 32.4 MiB keyword snapshot and a 329.4 MiB
HNSW graph. Peak process RSS, including eight-client throughput, was
52.6 MiB for keyword and 417.8 MiB for hybrid. Dividing by the measured
corpus size gives 100.5 MiB and 798.9 MiB per million passages, respectively.
The 5M-passage run was skipped. A filename inventory and a recursive
directory search found no existing MS MARCO passage dataset in the
benchmark workspaces, local dataset cache, or temporary benchmark directories.

## Reproduce

Use the original db-speed-1 data directory and Brain home, including the
saved Potion vectors, their SQLite chunk mapping, and the pinned model files.
The runner verifies the original Quora inputs and the ordered split ledger.
The measured vector snapshot SHA-256 is
`249f9456a7329f1e37fd5bd9d5cc6c235e6b50d375c74f637d37b5af58998348`.
The measured HNSW graph SHA-256 is
`2642eb0fe3cc1147aa5c3eebdfba9c08be3b50b8f67ccdec8f13357e12438d97`.
HNSW construction is parallel and a rebuild can change some neighbor orderings.

```sh
cargo build --manifest-path rust/Cargo.toml --locked --release --example evaluate
runner=rust/target/release/examples/evaluate
work=$(mktemp -d)
# Set db_speed to the original db-speed-1 directory.
model="$db_speed/brainhome/models/potion"
python3 bench/quora.py --data "$db_speed/data" --index "$work/index" --binary "$runner" \
  prepare --home "$db_speed/brainhome" --threads 6
python3 bench/quora.py --data "$db_speed/data" --index "$work/index" --binary "$runner" \
  evaluate --split test --throughput --output "$work/keyword.json" --rows "$work/keyword.csv"
python3 bench/quora.py --data "$db_speed/data" --index "$work/index" --binary "$runner" \
  evaluate --split test --throughput --model "$model" \
  --output "$work/hybrid.json" --rows "$work/hybrid.csv"
python3 bench/chart.py "$db_speed/reports/chart.csv" "$work/keyword.json" "$work/hybrid.json" \
  "$work/quora-1080x1350.png"
```

For recall, run `python3 bench/recall.py --original "$brain_bench" --binary "$runner"
--model "$model" --output "$work/recall.json"` in the original brain-bench-1
Python environment. It reads the pinned datasets and prepared `data/core`
indexes from that worktree.

## Verification

Cargo tests, all-target Clippy with warnings denied, the Python suite,
the split leak guard, public scrub, and Gitleaks passed. Rust and Python
matched 40/40 exact JSON payloads on each of two corpora. The default-CLI
README timing was rerun with a peak five-minute load of 4.92. The database
directory, corpus identity, Unicode, note-handle, and documentation
regressions failed on `c3a77d8` and passed on the measured build. The
`rust-1` worktree remains at `c3a77d8`.
