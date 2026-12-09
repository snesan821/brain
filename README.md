# brain

Search local Markdown notes with a CLI that cites the exact file and line. The Python CLI uses SQLite FTS5 and the Rust CLI uses embedded BM25 by default. Both offer optional local embeddings for semantic matches.

On BEIR Quora (Dec 8, 2026), Brain ranked **second of nine search engines** in both median latency and throughput, behind only PISA and ahead of Lucene/Anserini, Qdrant, Tantivy, SeekStorm, OpenSearch, Meilisearch and Elasticsearch. After that run, Brain's opt-in scored BM25 passed PISA on throughput (4,947 vs 3,010 queries per second), and Brain hybrid has the highest NDCG@10 of any engine tested (0.832125).

**BEIR Quora · Dell XPS 15, Intel i7-11800H · Dec 8, 2026.** Ranked by median latency, all nine engines in one run. Latency is measured with one client and QPS with 16.

<!-- Protocol and date: brain-speed-2-report-1208.md:44–50; brain-speed-4.final.md:3–5,32; REPORT.md:9. -->
<!-- quora-results -->
| Engine | p50 (ms) | QPS | NDCG@10 |
| --- | ---: | ---: | ---: |
| PISA <!-- brain-speed-2-report-1208.md:58 --> | 0.239093 | 3,217.77 | 0.804363 |
| **Brain** <!-- brain-speed-2-report-1208.md:60 --> | **0.573245** | **2,993.57** | **0.801589** |
| Lucene / Anserini <!-- brain-speed-2-report-1208.md:62 --> | 0.659154 | 2,682.44 | 0.804039 |
| Qdrant BM25 <!-- brain-speed-2-report-1208.md:66 --> | 1.346738 | 1,290.69 | 0.804239 |
| Tantivy <!-- brain-speed-2-report-1208.md:67 --> | 1.553166 | 1,423.58 | 0.805363 |
| SeekStorm <!-- brain-speed-2-report-1208.md:68 --> | 1.652693 | 823.59 | 0.803514 |
| OpenSearch <!-- brain-speed-2-report-1208.md:69 --> | 1.763285 | 1,086.91 | 0.804063 |
| Meilisearch <!-- brain-speed-2-report-1208.md:70 --> | 1.893821 | 1,174.48 | 0.584967 |
| Elasticsearch <!-- brain-speed-2-report-1208.md:71 --> | 1.916749 | 1,162.33 | 0.804063 |
<!-- /quora-results -->

After the speed rounds, Brain ran head-to-head with PISA on the same machine (separate runs):

| Engine | p50 (ms) | QPS | NDCG@10 |
| --- | ---: | ---: | ---: |
| PISA · scored-index run <!-- brain-speed-4.final.md:10 --> | 0.234 | 3,010 | 0.804363 |
| Brain · scored BM25 (opt-in) <!-- brain-speed-4.final.md:7 --> | 0.376 | 4,947 | 0.803577 |
| Brain · hybrid (scored-index run) <!-- brain-speed-4.final.md:9 --> | 0.823 | 2,731 | 0.832125 |
| PISA · default-engine run <!-- brain-speed-3.final.md:7 --> | 0.219 | 3,356 | 0.804363 |
| Brain · embedded plain BM25 <!-- brain-speed-3.final.md:8 --> | 0.405 | 4,036 | 0.803577 |
| Brain · embedded keyword (Rust CLI default) <!-- brain-speed-3.final.md:9 --> | 0.523 | 3,273 | 0.801589 |

![BEIR Quora scored-index run. PISA has the lowest p50 latency at 0.234 ms. Opt-in Brain scored BM25 has the highest throughput at 4,947 queries per second with 16 clients.](docs/benchmarks-beir-quora.png)

## Install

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

> Install brain with `uv tool install 'brain-notes-cli[mcp] @ git+https://github.com/snesan821/brain'`. Run `brain init /absolute/path/to/notes` once, then run `brain setup` and the command it prints for you, so you get the brain tools over MCP. Before answering questions about past work, search my notes with brain, open the cited lines, confirm the answer against them, and include the `file:line` citations. Without the MCP tools, run `brain find --json "your query"` instead.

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

In your own project, the default corpus is `./notes`. To use one notes folder from anywhere, run `brain init ~/notes`: it creates the folder if needed, saves it in your user config, and indexes it.

## Connect an agent

brain comes with an MCP server, plugins for Claude Code and Codex, and a skill. All of them run on your machine and read only the notes folder you chose with `brain init`.

Claude Code:

```text
/plugin install brain --marketplace snesan821/brain
```

That one-line install needs Claude Code 2.1.275 or later. On an older version, run `/plugin marketplace add snesan821/brain` and then `/plugin install brain@brain`.

Codex:

```sh
codex plugin marketplace add snesan821/brain
codex plugin add brain@brain
```

Both plugins start the server with `uvx`, so they need [uv](https://docs.astral.sh/uv/) but no separate install of brain. The plugins and `brain setup` point `uvx` at one release commit by its full SHA, so after the first start the server starts from uv's cache, even offline. To run `brain mcp` from an installed command instead, add the `[mcp]` extra: `uv tool install --force 'brain-notes-cli[mcp] @ git+https://github.com/snesan821/brain'`. The extra brings the official MCP SDK, 28 packages and about 33 MB in a fresh environment; the base install has no dependencies.

Other agents: `brain setup` prints the command that registers the server with Claude Code, Codex, and Gemini CLI, and the JSON block to paste into Cursor's `mcp.json`. Add `--apply` to run those commands. brain only runs each agent's own CLI and never edits agent config files.

```sh
brain setup
brain setup codex --apply
```

For the skill alone, without the server, run `npx skills add snesan821/brain`. It teaches an agent to search with `brain find --json` and cite what it finds.

The server offers eight tools: `search`, `ask`, `why`, `recent`, `read_note`, `remember`, `sync`, and `stats`. Each returns the same JSON as the matching command. `read_note` opens the lines behind a cite, but only for notes in the index, and it refuses symlinks, paths outside the notes folder, and files that are not Markdown. A note that changes while it is read, as it does while an editor saves it, is read again, so notes saved often still open. `remember` adds a dated entry to `inbox/YYYY-MM-DD.md` inside the notes folder and never changes text that is already there.

Key-shaped strings (API keys, access tokens, private key blocks including PGP keys, also when indented in a list or a quote) are replaced with `[redacted]` before a note is indexed, so search results, `read_note` and the index file show `[redacted]` instead. An index written by an earlier release, or written to since by one, is redacted as it is read, and the next `brain index` rebuilds it once and compacts the file, so none of the old text stays in it. The rebuild drops stored vectors, so run `brain embed` again if you use hybrid search. `remember` redacts keys in the text and the title and refuses a tag that looks like a key. Redaction matches common key formats only, so keep secrets out of your notes all the same. Start the server with `brain mcp --read-only`, or set `read_only = true`, to leave out `remember` and `sync`.

On the 10,000-note benchmark corpus below (50,000 passages), 100 `search` calls through one running server took 2.72 ms at the median and 3.32 ms at p95, measured from the client side with the official MCP Python client. That is lower than the command line because the server stays loaded between calls. `python benchmarks/bench_mcp.py` reproduces it.


## Configuration

Set the corpus with `--corpus DIR`, `BRAIN_CORPUS`, or the `corpus` key under `[brain]`. Each setting comes from the first of these that sets it: a command-line flag, a `BRAIN_*` environment variable, a project config, your user config, then the default. The project config is `brain.toml` or `.brain.toml` in the current folder, or the file named by `--config FILE` or `BRAIN_CONFIG`. Your user config lives at `${XDG_CONFIG_HOME:-~/.config}/brain/brain.toml`, and `brain init` writes it. Run `brain config` to see every setting, its value, and where it came from. A misspelled key stops brain with an error that names it. See [brain.toml.example](brain.toml.example) for every key.

The `[parse]` table changes how notes are read: `exclude` skips paths such as `"archive/**"`, `decision_markers` sets the words that mark a decision, `max_lines` and `max_chars` set passage size, and `frontmatter_date_keys` names the frontmatter fields that date a note. After changing `[parse]`, run `brain index --rebuild` once; until then brain refuses to search the old index. `[search]` sets the default result count, hybrid mode, and the BM25 weights for body, heading, and path. `[mcp]` picks which tools the server offers.

Brain keeps one index per corpus in your user data folder, `${XDG_DATA_HOME:-~/.local/share}/brain/index-<hash of the corpus path>.sqlite3`. The folder is created with mode 0700 and each index file with mode 0600. Because the name comes from the corpus path, use the same corpus path each time. On macOS, both CLIs resolve the corpus to the spelling stored on disk, so `~/notes` and `~/Notes` share one index. Nothing is written inside your notes or your working directory. Set a specific index path with `--db FILE`, `BRAIN_DB`, or the `database` TOML key. Relative paths in a config file resolve beside that file. Flag and environment paths resolve from the working directory. The local database contains note text, so treat it like the original notes.

`brain index` detects added, edited, and deleted Markdown files. Indexing requires a Unix platform with directory-relative, no-follow file opens. Corpus roots must resolve to valid UTF-8 paths. If an older Rust index has an ambiguous corpus path containing the replacement character U+FFFD, select a new database and reindex. Notes and folders it cannot index (non-UTF-8 names, unreadable files or folders, notes with more than one hard link, or changes while the run reads them) are skipped with a warning on stderr instead of stopping the run, and `--json` reports them as `skipped` and `skipped_folders`. A note that changes mid-run keeps its previous entry until the next run; a deleted note is removed. Run it when the corpus changes. `brain find` uses porter stemming and weighted BM25. `brain ask` returns evidence and highlights the newest dated match. `brain why` puts decisions first. `brain recent` lists dated passages, optionally filtered by a topic. See [AGENTS.md](AGENTS.md) for CLI flags, exit codes, and JSON fields.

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

Cargo installs the Rust binary directly from Git and uses C and C++ compilers to build bundled SQLite and the vector index. It needs Rust 1.88 or newer.

```sh
cargo install --locked --git https://github.com/snesan821/brain brain-notes-cli
brain demo --json
```

Rust and Python share the `brain` executable name, CLI settings, and SQLite index format. Either implementation can read or update an existing index. Rust supports `index`, `find`, `ask`, `why`, `recent`, `stats`, `config`, and `init`, including `--json`, and reads the same settings files. The MCP server, `setup`, and `remember` use the Python CLI. Python hybrid search uses BGE. Rust hybrid search uses a local Potion checkpoint.

The Rust `brain demo [QUERY]` command indexes and searches the 30 bundled sample notes in a temporary directory. Its default query is `greenhouse irrigation`, and it accepts `--limit` and `--json`.

For FTS5, both implementations normalize queries to NFC and split them into runs of Unicode 14.0 letters and numbers. Characters first assigned after Unicode 14.0 act as separators. A shared Unicode 14.0 lowercase mapping deduplicates query terms before SQLite FTS5 ranks the matches. For equal FTS5 scores, both implementations sort by ascending passage row ID, including at the result limit.

### Embedded Rust search

```sh
brain index --corpus ./examples/notes
brain find --corpus ./examples/notes --json "greenhouse irrigation"
```

Rust `brain find` defaults to embedded keyword search in a single process. It memory-maps the inverted index and uses English stemming, stop words, BM25, and a small boost for adjacent query terms. SQLite supplies the cited text and line numbers. On 500,000 generated passages, the default measured 2.35 ms end to end at p50, compared with 17.25 ms with `--legacy-fts5` in the same run. [CLI timing and method](https://github.com/snesan821/brain/blob/012b581/REPORT.md)
<!-- CLI timing: brain-speed-3.final.md:27. -->

Run `brain index` to build or refresh the snapshot alongside the database. When the snapshot is missing, stale, or unusable, default `find` uses FTS5 and prints `run brain index to rebuild the fast index` on stderr.

Use `find --fast` to require the snapshot, `find --legacy-fts5` to select SQLite, and `index --legacy-fts5` to refresh only SQLite. Custom BM25 column weights in `[search]` select FTS5 for default `find`. The shared FTS5 route also powers `ask` and `why`.

Run `brain index --scored-bm25` followed by `brain find --scored-bm25 "query"` to opt in to precomputed BM25 scores. Repeat the indexing flag after changing the corpus. In the Quora run, plain BM25 with scored postings measured 0.376 ms p50 and 4,947 QPS with 16 clients. Scored and reference rankings matched on 1,000/1,000 Quora queries in each Brain mode. Both CLI test corpora passed 40/40 exact JSON comparisons. [Scored-index report](REPORT.md)
<!-- Scored timing and parity: brain-speed-4.final.md:5–7,29,45. -->

Rust `find --json` reports `embedded-bm25`, `scored-bm25`, `fts5` or `potion-hybrid` in `mode`. Python `find --legacy-fts5 --json` also reports `fts5` for exact cross-CLI comparisons.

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
rebuild any embedded snapshot you use. Brain hybrid measured 0.832125 NDCG@10
on BEIR Quora. [Scored-index report](REPORT.md)

## How we measured BEIR Quora

- One Dell XPS 15 (Intel i7-11800H) and one dataset. Each run used a warm cache, the same 1,000 held-out queries over 522,931 passages, and scored the top 10 after removing the query's own passage. [Split ledger](SPLITS.md)
- The p50 column measures one-client latency through result IDs. QPS measures throughput with 16 concurrent clients on the same CPU lane. The field measurements keep the engines running. The end-to-end CLI measurements include process startup and JSON output on generated Markdown.
- Brain retrieves in process and runs its own analysis. Configurable rivals received pre-analyzed terms. Loopback results also include HTTP and response decoding. The scored index is opt-in and increased the size of the Quora keyword snapshot. Rival hybrid modes had no matched results in these runs. [Scored-index protocol](REPORT.md#beir-quora) · [Broad-field protocol](https://github.com/snesan821/brain/blob/dd6c3ed/REPORT.md#xps-protocol)

PISA had the fastest single-query p50 in all three runs. Brain's keyword search placed third among 14 measured configurations in the broad field, ahead of Lucene, Tantivy, Elasticsearch, OpenSearch, Qdrant, Meilisearch, and SeekStorm on p50. Plain BM25 led 16-client QPS in both seven-configuration runs, and Brain hybrid had the highest measured NDCG@10. [Broad-field results](https://github.com/snesan821/brain/blob/dd6c3ed/REPORT.md#quora-results) · [Default-engine results](https://github.com/snesan821/brain/blob/012b581/REPORT.md) · [Scored-index results](REPORT.md#beir-quora)

### Reproduce the Quora runs

Use Linux, the [field dependencies](bench/field-requirements.txt), and the original [BEIR Quora archive](https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/quora.zip) extracted under `$BENCH_DATA/quora`. Set `BENCH_WORK` and `BENCH_OUTPUT` to fresh directories, `BENCH_TEMPERATURE` to the Linux CPU package sensor, and `BENCH_MODEL` and `BENCH_GRAPH` to the pinned Potion model directory and graph. The graph preparation and adapter prerequisites are in the linked protocols.

In a checkout of the broad-field revision (`dd6c3ed`), the runner builds the examples, verifies the split, and writes the Quora pass summaries and rankings. [Broad-field setup](https://github.com/snesan821/brain/blob/dd6c3ed/REPORT.md#reproduce) · [Runner](scripts/bench-all.sh)

```sh
BENCH_LANE=3,4,11,12 scripts/bench-all.sh
```

For the two smaller runs, build the examples and set the benchmark environment in each revision's checkout.

```sh
cargo build --manifest-path rust/Cargo.toml --locked --release --example field --example evaluate
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 NUMBA_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
export IR_DATASETS_HOME="$BENCH_WORK/ir-datasets"
```

Run the default-engine comparison at `012b581`. [Default-engine setup and parity commands](https://github.com/snesan821/brain/blob/012b581/REPORT.md#reproduce)

```sh
taskset -c 3,4,11,12 python3 bench/field.py \
  --data "$BENCH_DATA" --work "$BENCH_WORK/quora" --output "$BENCH_OUTPUT" \
  --field rust/target/release/examples/field --evaluate rust/target/release/examples/evaluate \
  --temperature "$BENCH_TEMPERATURE" --cutoffs 10 \
  --model "$BENCH_MODEL" --graph "$BENCH_GRAPH" --brain-version "$(git rev-parse --short HEAD)" \
  --engines pisa brain-bm25 brain brain-hybrid lucene tantivy bm25s
```

Run the scored-index comparison at `5b4b821`, whose runner provides the `-scored` adapters. [Scored-index setup and parity commands](https://github.com/snesan821/brain/blob/5b4b821/REPORT.md#reproduce)

```sh
taskset -c 2,5,10,13 python3 bench/field.py \
  --data "$BENCH_DATA" --work "$BENCH_WORK/quora" --output "$BENCH_OUTPUT" \
  --field rust/target/release/examples/field --evaluate rust/target/release/examples/evaluate \
  --temperature "$BENCH_TEMPERATURE" --cutoffs 10 --build-runs 1 \
  --model "$BENCH_MODEL" --graph "$BENCH_GRAPH" --brain-version "$(git rev-parse --short HEAD)" \
  --engines pisa brain-bm25 brain-bm25-scored brain brain-scored brain-hybrid brain-hybrid-scored bm25s lucene tantivy
```

The table carries the source report filename and line in an HTML comment on each row. To check the numbers or rebuild the chart, supply the job report Markdown files in `inputs/` or pass their directory to `--inputs`. The chart uses the seven rows in `brain-speed-4.final.md:7–13`. Run the chart script in a separate Python environment with Matplotlib installed.

```sh
python3 scripts/check-readme-numbers.py --inputs inputs
python3 scripts/readme-chart.py --inputs inputs
```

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

Run `python3 benchmarks/bench_rust.py` from a checkout with Cargo, C and C++ compilers, Python, ripgrep, and the SQLite CLI. The runner builds Rust, installs the Python console script in a temporary environment, and prints result counts, formats, and individual index trials. See the [earlier Rust port measurements](benchmarks/RESULTS-rust.md) for the original build profile.

In the merged build, default Rust `brain find` used embedded BM25 and returned ten ranked JSON hits at 2.86 / 3.16 ms median/p90 on 10,000 notes and 2.92 / 3.19 ms on 100,000 notes under the same procedure.

An earlier December 8 scored-index run on 500,000 synthetic passages measured p50/p90 of 1.856/1.915 ms for embedded BM25, 1.798/1.883 ms for scored BM25, and 16.715/17.374 ms for FTS5. Each command emitted ten ranked JSON hits across 20 warm process launches. [Timing samples](bench/scored-verification.json)

[On the 522,931-passage BEIR Quora corpus with 1,000 held-out queries on an Intel Core i7-11800H, Brain BM25 returned warm, single-threaded top-10 results at 0.376 ms p50 (NDCG@10 0.803577); PISA was the fastest measured rival at 0.234 ms p50.](REPORT.md)

part of Drumlin Commons · installs and custom builds: [drumlinlabs.si](https://drumlinlabs.si/?ref=github-brain)
