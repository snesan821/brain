# CLI measurements from December 8, 2026

## Benchmarks

Measured December 8, 2026 on Linux with an Intel Core i7-11800H, the merged Cargo release build, and Python 3.12.3. The generated corpora contain 10,000 notes with 50,000 passages and 100,000 notes with 500,000 passages. Both CLIs searched for `greenhouse irrigation` through FTS5 and returned identical ranked JSON.

| Command | Result count | Output format | 10,000 notes | 100,000 notes |
| --- | ---: | --- | ---: | ---: |
| Rust `brain index --legacy-fts5` | 1 / 1 | JSON summary | 0.355 s (0.341–0.432) | 4.256 s (3.888–4.479) |
| Python `brain index` | 1 / 1 | JSON summary | 1.303 s (1.285–1.313) | 13.502 s (13.342–14.019) |
| Rust `brain find --legacy-fts5` | 10 / 10 | ranked JSON hits | 4.35 / 4.47 ms | 18.69 / 19.89 ms |
| Python `brain find --legacy-fts5` | 10 / 10 | ranked JSON hits | 47.17 / 47.98 ms | 60.97 / 65.69 ms |
| `rg -i -n` (substring baseline) | 2,000 / 20,000 | matching source lines | 13.05 / 13.90 ms | 78.60 / 80.43 ms |
| SQLite `LIKE` (substring baseline) | 2,000 / 20,000 | pipe-delimited file and passage line | 7.28 / 7.44 ms | 57.49 / 61.14 ms |

Result counts are shown in corpus-size order. Search timings show the median and p90 of 20 fresh processes after one warm-up per command, including startup and output. In this warm Rust and Python FTS5 comparison, the ratio of Python to Rust median search latency was 10.8× at 10,000 notes and 3.3× at 100,000 notes. The substring baselines emit all matches and illustrate different retrieval workloads.

Index timings show the median and min–max across four fresh databases per CLI. The runner reads the note files before each pair of builds and alternates implementation order. The spread shows index-run variance with the note cache warmed.

Run `python3 benchmarks/bench_rust.py` from a checkout with Cargo, C and C++ compilers, Python, ripgrep, and the SQLite CLI. The runner builds Rust, installs the Python console script in a temporary environment, and prints result counts, formats, and individual index trials. See the [earlier Rust port measurements](RESULTS-rust.md) for the original build profile.

In the merged build, default Rust `brain find` used embedded BM25 and returned ten ranked JSON hits at 2.86 / 3.16 ms median/p90 on 10,000 notes and 2.92 / 3.19 ms on 100,000 notes under the same procedure.

An earlier December 8 scored-index run on 500,000 synthetic passages measured p50/p90 of 1.856/1.915 ms for embedded BM25, 1.798/1.883 ms for scored BM25, and 16.715/17.374 ms for FTS5. Each command emitted ten ranked JSON hits across 20 warm process launches. [Timing samples](../bench/scored-verification.json)

[On the 522,931-passage BEIR Quora corpus with 1,000 held-out queries on an Intel Core i7-11800H, Brain BM25 returned warm, single-threaded top-10 results at 0.376 ms p50 (NDCG@10 0.803577); PISA was the fastest measured rival at 0.234 ms p50.](https://github.com/snesan821/brain/blob/e7ff2e31d692e78692840cdd9c526c1f3de7cbdc/REPORT.md)
