# brain settings

Each setting can come from five places. The first one that sets it wins:

1. a command-line flag, such as `--corpus` or `--limit`
2. a `BRAIN_*` environment variable
3. the project config: `--config FILE`, `BRAIN_CONFIG`, or `brain.toml` / `.brain.toml` in the current folder
4. the user config: `${XDG_CONFIG_HOME:-~/.config}/brain/brain.toml`, written by `brain init DIR`
5. the built-in default

`brain config` prints every setting with its value and source. Unknown keys and invalid values stop every command with exit code 2 and name the key.

| Key | Environment variable | Default | Meaning |
| --- | --- | --- | --- |
| `brain.corpus` | `BRAIN_CORPUS` | `./notes` | Notes folder. |
| `brain.database` | `BRAIN_DB` | per-user index | Index file. |
| `brain.inbox` | `BRAIN_INBOX` | `inbox` | Folder inside the notes folder where `remember` appends. No `.`, `..` or `~` parts and no spaces at either end of a part. |
| `brain.read_only` | `BRAIN_READ_ONLY` | `false` | Hide `remember` and `sync` from agents. |
| `search.limit` | `BRAIN_SEARCH_LIMIT` | `10` | Default hit count for `find` and the `search` tool. |
| `search.hybrid` | `BRAIN_SEARCH_HYBRID` | `false` | Use hybrid search by default (Python, needs `brain embed`). |
| `search.weights` | `BRAIN_SEARCH_WEIGHTS` | `{body = 1.0, heading = 0.6, path = 0.3}` | BM25 weight per column, each 0 to 1000. |
| `parse.exclude` | `BRAIN_PARSE_EXCLUDE` | `[]` | Globs of notes or folders to skip, such as `"archive/**"`. |
| `parse.decision_markers` | `BRAIN_PARSE_DECISION_MARKERS` | `["decision", "decisions", "decided", "we decided", "we chose", "we agreed"]` | Words that mark a decision at the start of a paragraph, list item or heading. `[]` turns decisions off. |
| `parse.max_lines` | `BRAIN_PARSE_MAX_LINES` | `15` | Most lines in one passage. |
| `parse.max_chars` | `BRAIN_PARSE_MAX_CHARS` | `1600` | Most characters in one passage. |
| `parse.frontmatter_date_keys` | `BRAIN_PARSE_FRONTMATTER_DATE_KEYS` | `["date", "created", "modified"]` | Frontmatter keys that date a note, first match wins. |
| `mcp.tools` | `BRAIN_MCP_TOOLS` | `recall`, `remember`, `sync` | Tools the MCP server offers. The others are `search`, `ask`, `why`, `recent`, `read_note` and `stats`. While this key is not set, they can still be called, as before `recall`; a list you set allows only what it names. |
| `mcp.index_on_start` | `BRAIN_MCP_INDEX_ON_START` | `true` | Index when the MCP server starts. |

List and table values in environment variables use TOML syntax, for example `BRAIN_PARSE_EXCLUDE='["archive/**"]'`.

Changing any `[parse]` setting changes how notes are split, so both CLIs refuse to use the old index with `settings changed; run brain index --rebuild` until you run that command. `[search]` and `[mcp]` settings take effect at once.
