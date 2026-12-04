# Using brain with an agent

Install with `uv tool install git+https://github.com/snesan821/brain` (or `pipx install git+https://github.com/snesan821/brain`); no checkout is needed. Run `brain index --corpus /absolute/path/to/notes` before the first query and again after notes change. Pass the same absolute `--corpus` on every call: the index is stored per user, keyed by that path, so commands work from any folder. For questions about past work, start with `brain find --json`, open the cited notes at their starting lines, and cite the relative paths in the answer. Use `ask` to surface dated evidence, `why` for decisions, and `recent` for status-like history. Ask returns evidence for an agent to interpret and does not call a text generator.

## Commands and flags

| Command | Arguments | Behavior |
| --- | --- | --- |
| `brain index` | | Incrementally index added, edited, and deleted notes. |
| `brain find QUERY` | `-n/--limit` (10), `--hybrid` | Rank passages by BM25 or fuse BM25 with local embeddings. |
| `brain ask QUERY` | `-n/--limit` (8) | Return BM25 evidence and the newest dated hit in that result set. |
| `brain why QUERY` | `-n/--limit` (10) | Return matching decisions before other matching passages, then rank by BM25. |
| `brain recent [QUERY]` | `-n/--limit` (20), `--days` (30) | Browse dated passages newest first. The topic is optional. |
| `brain stats` | | Show counts, index freshness, and embedding coverage. |
| `brain embed` | | Compute missing local vectors for passages in the current index. |

All commands accept `--corpus DIR`, `--db FILE`, `--config FILE`, `--json`, and `-h/--help`. Use quotes for multiword queries and `--` before a query that begins with a dash. Limits accept 1–1000. The recent window includes the date `--days` back through today, using the local calendar. See the [configuration guide](README.md#configuration) for defaults, environment variables, TOML, and how paths resolve.

Markdown discovery walks regular `.md` and `.markdown` files, including nested paths. Symlinks and `.git` folders are skipped. ISO dates in prose take priority over dates in enclosing headings, then the filename. Undated passages have a null date. Use `Decision:`, `Decided`, `We decided`, `We chose`, or `We agreed` at the start of a paragraph, list item, or heading to flag a decision. Stats count occurrences of Markdown and wiki links outside fenced code. Queries match up to 64 distinct words using porter stemming.

Indexes live in `${XDG_DATA_HOME:-~/.local/share}/brain/` (folder mode 0700, files 0600) unless `--db` is given. Notes with non-UTF-8 filenames or unreadable content are skipped with a warning on stderr; the exit code stays 0.

Hybrid requires `uv tool install --force 'brain-notes-cli[hybrid] @ git+https://github.com/snesan821/brain'` and a complete `brain embed` run after indexing. It runs the MIT-licensed [BAAI/bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5) model locally after downloading weights into `${XDG_CACHE_HOME:-~/.cache}/brain/models`. Hybrid returns one result per file.

## JSON schema, version 1

Each successful command writes a single UTF-8 JSON object followed by a newline. Every object includes `schema_version` (integer `1`) and `command` (the subcommand string). Fields are always present on their listed command. Empty searches return `hits: []` and exit 0. Operational errors exit 1 and argument errors exit 2, with diagnostics on stderr.

| Command | Additional fields |
| --- | --- |
| `index` | Integer `added`, `updated`, `removed`, `unchanged`, `notes`, `chunks`. |
| `find` | String `query`; `mode` is `"bm25"` or `"hybrid"`; array `hits`. |
| `ask` | String `query`; array `hits`; `latest` is a hit or null. |
| `why` | String `query`; array `hits`. |
| `recent` | String or null `query`; ISO dates `since` and `through`; array `hits`. |
| `stats` | Integer `notes`, `chunks`, `decisions`, `links`; nullable ISO date `newest_note` and UTC timestamp `indexed_at`; object `embeddings`. |
| `embed` | String `model`; integer `embedded`, `pending`, `added`. |

The `embeddings` object contains the string `model` and integer `embedded` and `pending` passage counts. `added` from `embed` counts vectors computed in that run. `indexed_at` records initialization or the last index change.

Each hit has string `file` (corpus-relative with forward slashes), integer `line` and `end` (inclusive, one-based), string `cite` (`file:line`), string `heading` (empty before a heading), nullable ISO `date`, Boolean `decision`, nullable numeric `score`, and string `text`. Larger scores rank higher within their ranking mode. For `why`, decisions sort first regardless of score. Recent results have a null score.

## Development

Install the test extra with `python -m pip install '.[test]'`, then run `pytest -q`. The core tests and privacy gate run without model weights. With the console script installed, `python benchmarks/bench.py` repeats the README benchmark with temporary indexes.