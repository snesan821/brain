# Rust CLI benchmark

These measurements are for the original Rust port at `c3a77d8`. Check out that revision to reproduce these runs. The [README benchmark](../README.md#benchmarks) covers the updated build.

Measured December 4, 2026 on Ubuntu 24.04.5 LTS, Linux 7.0.0-44-generic, with an 11th Gen Intel Core i7-11800H at 2.30 GHz, 16 logical CPUs, and 62.5 GiB RAM.

| Operation | 10,000 notes | 100,000 notes |
| --- | ---: | ---: |
| Passages | 50,000 | 500,000 |
| Rust index build (s) | 0.345 | 4.105 |
| Python index build (s) | 2.027 | 21.131 |
| Rust `brain find` median / p90 (ms) | 4.23 / 4.50 | 19.75 / 20.76 |
| Python `brain find` median / p90 (ms) | 49.87 / 52.96 | 63.52 / 68.32 |
| `rg -i -n` median / p90 (ms) | 13.10 / 14.08 | 81.73 / 91.08 |
| SQLite `LIKE` median / p90 (ms) | 22.12 / 25.07 | 208.82 / 220.28 |

The complete 100,000-note run took 37.912 s, including corpus generation, both index builds, and all query runs. The corresponding 10,000-note run took 4.716 s.

## Reproduce

From a checkout, run the benchmark with Python 3.11+, Cargo, a C compiler, ripgrep, and the SQLite CLI on your PATH. The runner builds the release and installs the Python console script in temporary directories. The static option selects the linkage used in the results above on the measured Linux host.

```sh
python3 benchmarks/bench_rust.py --static
```

The recorded run prepared the binaries separately. The commands below use generic names for the temporary paths from that run. The Python console script was installed from the unchanged Python source at `43f3724`.

```sh
bench_run=$(mktemp -d)
export CARGO_TARGET_DIR="$bench_run/target"
RUSTFLAGS='-C target-feature=+crt-static' cargo build --locked --release \
  --target x86_64-unknown-linux-gnu --manifest-path rust/Cargo.toml
mkdir "$bench_run/python-source"
git archive 43f3724 | tar -xf - -C "$bench_run/python-source"
UV_CACHE_DIR="$bench_run/uv" uv venv --python "$(command -v python3)" "$bench_run/python"
UV_CACHE_DIR="$bench_run/uv" uv pip install --python "$bench_run/python/bin/python3" \
  "$bench_run/python-source[test]"
"$bench_run/python/bin/python3" benchmarks/bench_rust.py --notes 10000 100000 \
  --rust "$CARGO_TARGET_DIR/x86_64-unknown-linux-gnu/release/brain" \
  --python-brain "$bench_run/python/bin/brain"
```

The runner calls [the original corpus generator](bench.py) with each note count. It writes five passages per note, 1,000 notes per directory, and cycles through ten subjects. Both CLI index builds start from a fresh database over the same generated files. Query time includes starting a fresh process and capturing its output. Each command gets one untimed warm-up and 20 timed runs. The p90 is the 18th value in ascending order.

The subprocess commands below use `notes`, `rust.sqlite3`, and `python.sqlite3` relative to the temporary run directory.

```sh
"$rust_brain" --corpus notes --db rust.sqlite3 index --json
"$python_brain" --corpus notes --db python.sqlite3 index --json
"$rust_brain" --corpus notes --db rust.sqlite3 find 'greenhouse irrigation' --json
"$python_brain" --corpus notes --db python.sqlite3 find 'greenhouse irrigation' --json
rg -i -n --color never -- 'greenhouse irrigation' notes
sqlite3 -batch -noheader -readonly -init /dev/null python.sqlite3 \
  "SELECT n.path, c.line FROM chunks c JOIN notes n ON n.id = c.note
   WHERE c.text LIKE '%greenhouse irrigation%';"
```

The runner passes absolute paths for the corpus and database files. Both Brain commands return the same ten ranked BM25 hits with full JSON metadata. Ripgrep emits every matching source line, and SQLite `LIKE` emits the file and starting line of every matching passage. The substring baselines also include writing their full results.

## Tools and binary

| Tool | Installed version |
| --- | --- |
| `rustc` | `1.99.0 (b940084d7 2026-09-28)`, LLVM 23.1.1 |
| `cargo` | `1.99.0 (5f94df478 2026-08-27)` |
| `python3` | `3.12.3`, linked with SQLite `3.45.1` |
| `rg` | `15.2.0 (rev e89fff89ac)` |
| `sqlite3` | `3.50.6 2025-09-22 18:50:24 9cc554372371e07bf01d8070a64d461ac85b91be6eef0e642ed129a0c7fa8105 (64-bit)` |
| Bundled SQLite for Rust | `3.53.2` with FTS5 |
| C compiler | GCC `13.3.0-6ubuntu2~24.04.1` |
| C runtime | glibc `2.39-0ubuntu8.12` |

The release measured **6,434,352 bytes (6.43 MB, 6.14 MiB)**. It uses bundled SQLite and static glibc on `x86_64-unknown-linux-gnu`. `file` identifies it as a stripped static PIE, and `readelf -d` shows zero `NEEDED` entries. The default Cargo release also bundles SQLite and dynamically links `libgcc_s.so.1`, `libm.so.6`, `libc.so.6`, and `ld-linux-x86-64.so.2` on this host. A musl target was absent from the installed toolchain.

## Rank parity

Both CLIs use the same weighted BM25 calculation and sort equal scores by ascending FTS5 row ID before taking the first ten hits. Each row ID is the passage ID in that index. Fresh indexes allocate them in the same sorted Markdown traversal and passage order. The golden test compares the complete versioned JSON objects for 40 queries on each corpus, including hit order, passage start and end lines, scores, dates, and text.

## Startup and build profile

In a separate 10,000-note run, the release variants shared one warmed Rust-built index. Each used the same `find --json` command with one warm-up and 20 fresh processes. Static variants changed one setting at a time from the measured release profile, which uses thin LTO, the default codegen unit count, symbol stripping, and the default release optimization level.

| Release variant | Bytes | Median (ms) | p90 (ms) |
| --- | ---: | ---: | ---: |
| Static glibc | 6,434,352 | 3.606 | 3.768 |
| Dynamic glibc | 5,337,464 | 3.685 | 3.913 |
| Static, `CARGO_PROFILE_RELEASE_LTO=false` | 6,451,136 | 3.196 | 3.662 |
| Static, `CARGO_PROFILE_RELEASE_CODEGEN_UNITS=1` | 6,007,760 | 3.331 | 3.706 |
| Static, `CARGO_PROFILE_RELEASE_STRIP=false` | 9,902,784 | 3.396 | 3.589 |
| Static, `CARGO_PROFILE_RELEASE_OPT_LEVEL=s` | 5,108,656 | 3.507 | 3.834 |

Build the static variants with the release build command above and the indicated environment variable. The dynamic build uses the same command with `RUSTFLAGS` unset.

A temporary instrumented copy of the static build recorded monotonic timestamps at entry to `main`, before database setup, after index validation, after lexical hit collection, after JSON formatting, and after the transaction closed and stdout flushed. The parent timed each complete invocation. The difference between parent wall time and measured child time covers launch, exit, and output capture. Each phase has its own median over 20 runs.

| Phase | Median (ms) |
| --- | ---: |
| Residual process overhead | 0.662 |
| CLI parsing and settings | 0.115 |
| SQLite open and index validation | 0.179 |
| Query tokenization, FTS5 ranking, and hit retrieval | 2.326 |
| JSON formatting | 0.006 |
| Transaction close and stdout flush | 0.066 |
