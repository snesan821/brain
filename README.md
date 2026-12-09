# brain

Search local Markdown notes with a CLI that cites the exact file and line. The Rust CLI uses an embedded BM25 index by default. The Python CLI uses SQLite FTS5. Both support optional local embeddings.

Install the Rust CLI with Cargo and a C and C++ toolchain, or install the Python CLI with [uv](https://docs.astral.sh/uv/) or [pipx](https://pipx.pypa.io/). The Python installation requires Python 3.11 or newer with SQLite FTS5. No checkout is needed.

```sh
cargo install --locked --git https://github.com/snesan821/brain brain-notes-cli
# or
uv tool install git+https://github.com/snesan821/brain
# or
pipx install git+https://github.com/snesan821/brain
```

### Switch between Cargo and uv

Both installers provide a command named `brain`. To replace Cargo's installation with uv's, uninstall the Cargo package and install with uv.

```sh
cargo uninstall brain-notes-cli
uv tool install git+https://github.com/snesan821/brain
```

To replace uv's installation with Cargo's, uninstall the uv package and install with Cargo. If you used pipx, run `pipx uninstall brain-notes-cli` for that installation.

```sh
uv tool uninstall brain-notes-cli
cargo install --locked --git https://github.com/snesan821/brain brain-notes-cli
```

If you keep both installations, put the preferred bin directory first on `PATH`. Use `uv tool dir --bin` to locate uv's bin directory. Cargo uses `~/.cargo/bin` by default. Reinstalling with `uv tool install --force` updates uv's installation. After switching, verify the resolved executable in your shell.

```sh
hash -r
command -v brain
```

### Tell your agent

> Install brain with `uv tool install git+https://github.com/snesan821/brain` (or `pipx install git+https://github.com/snesan821/brain`). Index my notes with `brain index --corpus /absolute/path/to/notes`, and run it again after notes change. Before answering questions about past work, run `brain find --json --corpus /absolute/path/to/notes "your query"`. Open the cited lines, confirm the answer against them, and include the `file:line` citations. All commands work from any folder as long as you pass the same absolute `--corpus` path.

## Try it

The sample notes live in this repository, so clone it first:

```sh
git clone https://github.com/snesan821/brain
cd brain
export BRAIN_CORPUS=./examples/notes
brain index
brain find --json "greenhouse irrigation"
brain ask "greenhouse irrigation"
brain why "watering schedule"
brain recent --days 3650 "greenhouse"
brain stats
```

All 30 example notes are synthetic. `brain index` reports 30 notes and 180 passages, and `brain ask "greenhouse irrigation"` ends with:

```text
Newest dated hit: 2026-11-09-greenhouse-review.md:3 (2026-11-09)
```

In your own project, the default corpus is `./notes`.

## Configuration

Set the corpus with `--corpus DIR`, `BRAIN_CORPUS`, or the `corpus` key under `[brain]`. Brain looks for `brain.toml` and then `.brain.toml` in the current directory. Select a different file with `--config FILE` or `BRAIN_CONFIG`. See [brain.toml.example](brain.toml.example).

Brain keeps one index per corpus in your user data folder, `${XDG_DATA_HOME:-~/.local/share}/brain/index-<hash of the corpus path>.sqlite3`. The folder is created with mode 0700 and each index file with mode 0600. Because the name comes from the corpus path, use the same corpus path each time. Nothing is written inside your notes or your working directory. Set a specific index path with `--db FILE`, `BRAIN_DB`, or the `database` TOML key. Settings resolve in this order from highest to lowest priority: command-line flags, environment, TOML, defaults. Relative TOML values resolve beside that file. Flag and environment paths resolve from the working directory. The local database contains note text, so treat it like the original notes.

`brain index` detects added, edited, and deleted Markdown files. Indexing requires a Unix platform with directory-relative, no-follow file opens. Corpus roots must resolve to valid UTF-8 paths. If an older Rust index has an ambiguous corpus path containing the replacement character U+FFFD, select a new database and reindex. Notes with non-UTF-8 filenames and notes that cannot be read are skipped with a warning on stderr instead of stopping the run. Run it when the corpus changes. `brain find` uses porter stemming and weighted BM25. `brain ask` returns evidence and highlights the newest dated match. `brain why` puts decisions first. `brain recent` lists dated passages, optionally filtered by a topic. See [AGENTS.md](AGENTS.md) for CLI flags, exit codes, and JSON fields.

## Optional Python hybrid search

Install the extra (`--force` replaces the base install of the same command), index the notes, and compute vectors. Run this from the clone made above:

```sh
uv tool install --force 'brain-notes-cli[hybrid] @ git+https://github.com/snesan821/brain'
export BRAIN_CORPUS=./examples/notes
brain index
brain embed
brain find --hybrid --json "how do we keep seed trays evenly damp?"
```

Hybrid uses the 384-dimensional, MIT-licensed [BAAI/bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5) model via FastEmbed's [quantized ONNX distribution](https://huggingface.co/Qdrant/bge-small-en-v1.5-onnx-Q). First use downloads weights into a per-user cache, `${XDG_CACHE_HOME:-~/.cache}/brain/models`. Inference runs locally, and the index stores vectors alongside the text. Hybrid combines BM25 and cosine similarity using reciprocal rank fusion, with one result per file. After reindexing changed notes, run `brain embed` to fill in missing vectors. Core commands work offline with the base install.

## Rust CLI

Cargo installs the Rust binary directly from Git. Building requires C and C++ compilers for bundled SQLite and the vector index.

```sh
cargo install --locked --git https://github.com/snesan821/brain brain-notes-cli
brain demo --json
```

Rust and Python share the `brain` executable name, CLI settings, SQLite index format, and versioned JSON. Either implementation can read or update an existing SQLite index. Pass `brain find --legacy-fts5` to select the matching FTS5 ranking explicitly.

The Rust `brain demo [QUERY]` command indexes and searches the 30 bundled sample notes in a temporary directory. Its default query is `greenhouse irrigation`, and it accepts `--limit` and `--json`.

The FTS5 path in both implementations normalizes queries to NFC and splits them into runs of Unicode 14.0 letters and numbers. Characters first assigned after Unicode 14.0 act as separators. A shared Unicode 14.0 lowercase mapping deduplicates query terms before SQLite FTS5 ranks the matches. For equal FTS5 scores, both implementations sort by ascending passage row ID, including at the result limit.

### Embedded Rust search

```sh
brain index --corpus ./examples/notes
brain find --corpus ./examples/notes --json "greenhouse irrigation"
```

The fast path uses a memory-mapped inverted index, English stemming and stop
words, BM25, and a small boost for matching adjacent query terms. It returns
file and line citations from the SQLite database. Run `brain index` to create or
refresh the adjacent snapshot. Rust `find` falls back to SQLite FTS5 for a
Python-created database or after a Python `index` invalidates the snapshot.
Use `find --fast` to require a current embedded snapshot or `find --legacy-fts5`
to select FTS5. Use `index --legacy-fts5` to refresh only SQLite.

To try the Rust scored BM25 index, run `brain index --scored-bm25` and
`brain find --scored-bm25 "query"` against the same corpus. Use the indexing
flag again after the corpus changes. This stores precomputed BM25 scores in
the snapshot and preserves the existing ranking and citations. [Benchmark](REPORT.md)

For Rust hybrid search, put the tokenizer and weights from the March 27, 2026 MIT-licensed
Potion checkpoint in one directory. [Pinned Potion base 8M files](https://huggingface.co/minishlab/potion-base-8M/tree/bf8b056651a2c21b8d2565580b8569da283cab23)

```sh
model_dir=./potion-model
model_url=https://huggingface.co/minishlab/potion-base-8M/resolve/bf8b056651a2c21b8d2565580b8569da283cab23
mkdir -p "$model_dir"
curl --fail --location "$model_url/tokenizer.json" -o "$model_dir/tokenizer.json"
curl --fail --location "$model_url/model.safetensors" -o "$model_dir/model.safetensors"
brain index --corpus ./examples/notes
brain embed --model-dir "$model_dir" --corpus ./examples/notes
brain find --hybrid --model-dir "$model_dir" --corpus ./examples/notes --json "keep seedlings watered"
```

Rust checks both file digests and encodes queries locally. Hybrid merges BM25
with cosine similarity from a float16 HNSW index. After indexing changed
notes, rerun `embed` to refresh the hybrid snapshot. The SQLite database
remains the source for cited passages. If you move or restore the database,
rebuild any embedded snapshot you use.

## Benchmarks

Measured December 8, 2026 on Linux with an Intel Core i7-11800H, the Cargo release build, and Python 3.12.3. The generated corpora contain 10,000 notes with 50,000 passages and 100,000 notes with 500,000 passages. Both CLIs returned identical ranked JSON for `greenhouse irrigation` through SQLite FTS5. The embedded search was measured on the same generated notes.

| Command | Result count | Output format | 10,000 notes | 100,000 notes |
| --- | ---: | --- | ---: | ---: |
| Rust `brain index --legacy-fts5` | 1 / 1 | JSON summary | 0.340 s (0.323–0.358) | 3.731 s (3.512–3.895) |
| Python `brain index` | 1 / 1 | JSON summary | 1.239 s (1.215–1.244) | 12.087 s (11.968–12.321) |
| Rust `brain find` (embedded) | 10 / 10 | ranked JSON hits | 2.14 / 2.26 ms | 2.35 / 2.42 ms |
| Rust `brain find --legacy-fts5` | 10 / 10 | ranked JSON hits | 3.62 / 3.83 ms | 17.25 / 17.74 ms |
| Python `brain find` | 10 / 10 | ranked JSON hits | 41.33 / 42.52 ms | 55.70 / 56.07 ms |
| `rg -i -n` (substring baseline) | 2,000 / 20,000 | matching source lines | 21.24 / 22.10 ms | 181.71 / 183.63 ms |
| SQLite `LIKE` (substring baseline) | 2,000 / 20,000 | pipe-delimited file and passage line | 18.79 / 19.56 ms | 180.64 / 181.89 ms |

Result counts are shown in corpus-size order. Search timings show the median and p90 of 20 fresh processes after one warm-up per command, including startup and output. In the warm Rust and Python FTS5 comparison, Rust's median search time was 11.4× faster at 10,000 notes and 3.2× faster at 100,000 notes. In the warm Rust measurements, embedded search took 2.35 ms p50 versus 17.25 ms p50 for FTS5 at 100,000 notes. The substring baselines emit all matches and illustrate different retrieval workloads.

Index timings show the median and min–max across four fresh databases per CLI. The runner reads the note files before each pair of builds and alternates implementation order. The spread shows index-run variance with the note cache warmed.

The December 8 scored-index rerun used the same 500,000-passage workload, with ten ranked JSON hits per command and 20 warm process launches per route. [Timing samples](bench/scored-verification.json)

| Rust route | Returned hits | Format | p50 / p90 |
| --- | ---: | --- | ---: |
| Default embedded | 10 | ranked JSON hits | 1.856 / 1.915 ms |
| `--scored-bm25` | 10 | ranked JSON hits | 1.798 / 1.883 ms |
| `--legacy-fts5` | 10 | ranked JSON hits | 16.715 / 17.374 ms |

Run `python3 benchmarks/bench_rust.py` from a checkout with Cargo, C and C++ compilers, Python, ripgrep, and the SQLite CLI. The runner builds Rust, installs the Python console script in a temporary environment, and prints result counts, formats, and individual index trials. See the [earlier Rust port measurements](benchmarks/RESULTS-rust.md) for the original build profile.

The [retrieval benchmark](REPORT.md) compares the embedded Rust paths with other
engines on the same machine. It includes held-out Quora quality, warm latency,
throughput, and index costs. Keyword reranking reads analyzed tokens from
memory-mapped segment files. Run `brain index` to upgrade an existing keyword snapshot.
An existing hybrid graph is reused during a keyword-only upgrade.

part of Drumlin Commons · installs and custom builds: [drumlinlabs.si](https://drumlinlabs.si/?ref=github-brain)
