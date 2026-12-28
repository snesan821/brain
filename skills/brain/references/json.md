# brain JSON output

Every command run with `--json`, and every MCP tool result except `recall` (plain text), is one JSON object with `schema_version` (always `1`) and `command`. Later releases may add fields, so ignore fields you do not know.

## Hits

`find`, `ask`, `why` and `recent` return `hits`, a list of objects with:

| Field | Meaning |
| --- | --- |
| `file` | Note path relative to the notes folder, with forward slashes. A key in it shows as `[redacted-1a2b3c]`; `read_note` and `recall` accept that. |
| `line`, `end` | First and last line of the passage, counted from 1. |
| `cite` | `file:line`, ready to quote. |
| `heading` | The nearest heading above the passage, or an empty string. |
| `date` | ISO date from the passage, its heading, the note's frontmatter or the file name, else `null`. |
| `decision` | `true` when the passage starts with a decision marker. |
| `score` | Higher ranks higher. `null` for `recent`. |
| `text` | The passage text. |

`find` adds `query` and `mode` (`bm25` or `hybrid` for ordinary Python searches, `fts5` for explicit SQLite search or Rust fallback, and `embedded-bm25`, `scored-bm25`, or `potion-hybrid` for the Rust engines). `ask` adds `latest`, the newest dated hit or `null`. `recent` adds `since` and `through`.

## read_note (MCP only)

`file`, `line`, `end`, `cite`, `lines` (total lines in the note), `clamped` (the range was cut to `max_lines` or 100,000 characters), `redacted` (key-shaped strings replaced in the range; each line of a private key block counts once) and `text`.

## remember

`file` (the inbox day file), `line`, `end`, `cite` (points at the entry heading), `decision`, `redacted` (replacements in the text and title) and `index` (the index counts after the write).

## keep

`files` (the chat files written), `messages` (new ones in the transcript), `kept`, `left_out` (places that looked like secrets), `unclear` (requests to take something back that removed nothing, or not all), `index` and `embedding`.

## sync (MCP only)

`index` (index counts), `embed` (vector counts when hybrid search is on, else `null`) and `imports`.

## Errors

The command line exits 1 for operational errors and 2 for bad arguments or settings, with a `brain: ...` message on stderr. MCP tools return `isError: true` with the same message as text.
