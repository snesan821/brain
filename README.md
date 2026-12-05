# brain

Search local Markdown notes with a CLI that cites the exact file and line. SQLite FTS5 powers the default search, with optional local embeddings for semantic matches.

Install with [uv](https://docs.astral.sh/uv/) or [pipx](https://pipx.pypa.io/). Python 3.11 or newer with SQLite FTS5 is required, and no checkout is needed:

```sh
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

Brain keeps one index per corpus in your user data folder, `${XDG_DATA_HOME:-~/.local/share}/brain/index-<hash of the corpus path>.sqlite3`. The folder is created with mode 0700 and each index file with mode 0600. Because the name comes from the corpus path, use the same corpus path each time. On macOS, both CLIs resolve the corpus to the spelling stored on disk, so `~/notes` and `~/Notes` share one index. Nothing is written inside your notes or your working directory. Set a specific index path with `--db FILE`, `BRAIN_DB`, or the `database` TOML key. Settings resolve in this order from highest to lowest priority: command-line flags, environment, TOML, defaults. Relative TOML values resolve beside that file. Flag and environment paths resolve from the working directory. The local database contains note text, so treat it like the original notes.

`brain index` detects added, edited, and deleted Markdown files. Indexing requires a Unix platform with directory-relative, no-follow file opens. Corpus roots must resolve to valid UTF-8 paths. If an older Rust index has an ambiguous corpus path containing the replacement character U+FFFD, select a new database and reindex. Notes and folders it cannot index (non-UTF-8 names, unreadable files or folders, or changes while the run reads them) are skipped with a warning on stderr instead of stopping the run, and `--json` reports them as `skipped` and `skipped_folders`. A note that changes mid-run keeps its previous entry until the next run; a deleted note is removed. Run it when the corpus changes. `brain find` uses porter stemming and weighted BM25. `brain ask` returns evidence and highlights the newest dated match. `brain why` puts decisions first. `brain recent` lists dated passages, optionally filtered by a topic. See [AGENTS.md](AGENTS.md) for CLI flags, exit codes, and JSON fields.

## Optional hybrid search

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

Cargo installs the Rust binary directly from Git and uses a C compiler to build bundled SQLite. It needs Rust 1.88 or newer.

```sh
cargo install --locked --git https://github.com/snesan821/brain brain-notes-cli
brain demo --json
```

Rust and Python share the `brain` executable name, CLI settings, and SQLite index format. Either implementation can read or update an existing index. Rust supports `index`, `find`, `ask`, `why`, `recent`, and `stats`, including `--json`. Hybrid search and embedding generation remain Python-only.

The Rust `brain demo [QUERY]` command indexes and searches the 30 bundled sample notes in a temporary directory. Its default query is `greenhouse irrigation`, and it accepts `--limit` and `--json`.

Both implementations normalize queries to NFC and split them into runs of Unicode 14.0 letters and numbers. Characters first assigned after Unicode 14.0 act as separators. A shared Unicode 14.0 lowercase mapping deduplicates query terms before SQLite FTS5 ranks the matches. For equal BM25 scores, both implementations sort by ascending passage row ID, including at the result limit.

## Benchmarks

Measured December 4, 2026 on Linux with an Intel Core i7-11800H, the Cargo release build, and Python 3.12.3. The generated corpora contain 10,000 notes with 50,000 passages and 100,000 notes with 500,000 passages. Both CLIs searched for `greenhouse irrigation` and returned identical ranked JSON.

| Command | Result count | Output format | 10,000 notes | 100,000 notes |
| --- | ---: | --- | ---: | ---: |
| Rust `brain index` | 1 / 1 | JSON summary | 0.361 s (0.319–0.386) | 3.722 s (3.419–4.447) |
| Python `brain index` | 1 / 1 | JSON summary | 1.114 s (1.087–1.166) | 11.218 s (10.731–11.395) |
| Rust `brain find` | 10 / 10 | ranked JSON hits | 3.19 / 3.47 ms | 15.80 / 16.76 ms |
| Python `brain find` | 10 / 10 | ranked JSON hits | 40.90 / 41.79 ms | 53.77 / 54.51 ms |
| `rg -i -n` (substring baseline) | 2,000 / 20,000 | matching source lines | 11.93 / 12.84 ms | 69.47 / 70.58 ms |
| SQLite `LIKE` (substring baseline) | 2,000 / 20,000 | pipe-delimited file and passage line | 18.98 / 19.37 ms | 176.85 / 180.36 ms |

Result counts are shown in corpus-size order. Search timings show the median and p90 of 20 fresh processes after one warm-up per command, including startup and output. For this warm Rust and Python comparison, Rust's median search time was 12.8× lower at 10,000 notes and 3.4× lower at 100,000 notes. The substring baselines emit all matches and illustrate different retrieval workloads.

Index timings show the median and min–max across four fresh databases per CLI. The runner reads the note files before each pair of builds and alternates implementation order. The spread shows index-run variance with the note cache warmed.

Run `python3 benchmarks/bench_rust.py` from a checkout with Cargo, a C compiler, Python, ripgrep, and the SQLite CLI. The runner builds Rust, installs the Python console script in a temporary environment, and prints result counts, formats, and individual index trials. See the [earlier Rust port measurements](benchmarks/RESULTS-rust.md) for the original build profile.

part of Drumlin Commons · installs and custom builds: [drumlinlabs.si](https://drumlinlabs.si/?ref=github-brain)