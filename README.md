# brain

Search local Markdown notes with a CLI that cites the exact file and line. SQLite FTS5 powers the default search, with optional local embeddings for semantic matches.

Install with [uv](https://docs.astral.sh/uv/) or [pipx](https://pipx.pypa.io/). Python 3.11 or newer with SQLite FTS5 is required, and no checkout is needed:

```sh
uv tool install git+https://github.com/snesan821/brain
# or
pipx install git+https://github.com/snesan821/brain
```

This installs the `brain` command. If a different `brain` command is already on your PATH, `uv tool install --force` replaces it; use `uv tool install --force git+https://github.com/snesan821/brain` only when you want that.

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

`brain index` detects added, edited, and deleted Markdown files. Notes with non-UTF-8 filenames and notes that cannot be read are skipped with a warning on stderr instead of stopping the run. Run it when the corpus changes. `brain find` uses porter stemming and weighted BM25. `brain ask` returns evidence and highlights the newest dated match. `brain why` puts decisions first. `brain recent` lists dated passages, optionally filtered by a topic. See [AGENTS.md](AGENTS.md) for CLI flags, exit codes, and JSON fields.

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

Cargo installs the Rust binary directly from Git and uses a C compiler to build bundled SQLite.

```sh
cargo install --locked --git https://github.com/snesan821/brain brain-notes-cli
brain demo --json
```

Rust and Python share the `brain` executable name, CLI settings, and SQLite index format. Either implementation can read or update an existing index. Rust supports `index`, `find`, `ask`, `why`, `recent`, and `stats`, including `--json`. Hybrid search and embedding generation remain Python-only.

The Rust `brain demo [QUERY]` command indexes and searches the 30 bundled sample notes in a temporary directory. Its default query is `greenhouse irrigation`, and it accepts `--limit` and `--json`.

For equal BM25 scores, both implementations sort by ascending passage row ID, including at the result limit.

## Benchmarks

On a generated corpus of 10,000 notes, the Rust release binary indexed 50,000 passages in 0.345 s. The Python CLI took 2.027 s. Search timings include process startup, lookup, and output.

| Command | Median (ms) | p90 (ms) |
| --- | ---: | ---: |
| Rust `brain find` | 4.23 | 4.50 |
| Python `brain find` | 49.87 | 52.96 |
| `rg -i -n` | 13.10 | 14.08 |
| SQLite `LIKE` | 22.12 | 25.07 |

See the [December 4, 2026 results](benchmarks/RESULTS-rust.md) for the 100,000-note run, how to reproduce the benchmark, and the release binary size.

part of Drumlin Commons · installs and custom builds: [drumlinlabs.si](https://drumlinlabs.si/?ref=github-brain)