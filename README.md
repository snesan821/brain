# Brain

Brain searches local Markdown notes for you and your coding agent. It returns ranked passages with file paths and line numbers so you can open the source.

## Install

Choose one installer. The first needs [uv](https://docs.astral.sh/uv/), which also fetches a Python that is new enough. The Python package includes the MCP server with the `mcp` extra.

```sh
uv tool install 'brain-notes-cli[mcp] @ git+https://github.com/snesan821/brain'
# Or install the Rust CLI
cargo install --locked --git https://github.com/snesan821/brain brain-notes-cli
```

Both install `brain`. If the wrong one comes first on your `PATH`, check `command -v brain` and remove the unwanted copy with `cargo uninstall brain-notes-cli` or `uv tool uninstall brain-notes-cli`.

<details>
<summary>Connect an agent</summary>

Run `brain init` as shown below. With Python, `brain setup` prints instructions for registering `brain mcp`. You can also install a plugin or skill.

- Claude Code — `/plugin install brain --marketplace snesan821/brain`
- Codex — `codex plugin marketplace add snesan821/brain` then `codex plugin add brain@brain`
- Skill only — `npx skills add snesan821/brain`

</details>

## Example

Index your notes folder once, then search it from any directory.

```sh
brain init "$HOME/notes"
brain find "greenhouse irrigation"
```

## Passwords in your notes

Before Brain indexes a note it replaces passwords, keys and codes with `[redacted]`: `password: X`, a column named Password, `mysql -pX`, a token such as `ghp_...`, a key block, base64 that holds one of these. Your files stay as they are. The index, the answers and the error messages do not show what the rules found.

**It does not find everything.** In new English cases about one in ten got through at first sight, in new German, French, Spanish and Dutch ones about one in five: mostly passwords and door codes that nothing around them names. Ordinary text was rarely touched: 6 of 260 harmless look-alikes in the last three sets, mostly prices. Keep secrets out of notes where you can. [What it hides and what not](AGENTS.md#commands-and-flags), [how it was tested](KEEP.md#the-filter-for-notes)

## Keep your chats, and forget

New in 0.3.0, Python only, and off until you switch it on. Brain can keep every chat with your coding agent as a note, so the next session finds what you said in this one.

```sh
brain keep --setup               # makes the folder and prints a hook to paste into Claude Code's settings
brain keep chat.json             # any other tool: hand over a transcript yourself
brain forget "Red Lion"          # shows what would go
brain forget "Red Lion" --yes    # removes exactly that, and keeps copies of the changed files
```

**What it keeps.** What you and the assistant said, as plain Markdown in the folder `brain-chats` in your notes, one file for each session and day. No tool calls, no tool results, no thoughts, and at most 8,000 characters of one message. You can read, edit or delete these files like any note. Brain sends them nowhere; your assistant sees the passages that it looks up.

**What it leaves out.** Before anything is written it drops sentences that seem to hold a password, a door or alarm code, a PIN, a card number or a key. It drops whole messages that you mark as private, such as "between you and me" or "don't store them"; of a message over 1,000 characters only that paragraph. Phone numbers, order numbers, dates and prices are meant to stay.

**What it misses.** These are rules about English wording. They do not understand what you mean, so some secrets stay. On 12 new invented people with 47 secrets, many in dialect or in roundabout words, 13 were still in the files. Of 129 ordinary facts beside them, one was lost. A key behind a plain label ("API key", then the key) is left out when it looks like a key, but not when it is an ordinary word on a line of its own or stands behind a company name alone ("Stripe: ..."). Don't tell an assistant what must never be written down. [How this was tested](KEEP.md)

**How to take something back.** Say "forget what I just said" or "please don't store that" right away. The message before it and the replies to that are not kept, or go from the note if the chat was kept already. It reaches no further: "forget what I said about X" counts only when X is in the message right before. Otherwise nothing is removed, and you use `brain forget`. `brain keep` prints when it saw a request that was not clear, but it does not notice every wording. "Don't delete my last message", "never mind, keep it", a question, a quote or somebody else's words are no such request and remove nothing. In the test above, 12 of 22 names and details that people took back were still there, mostly because they were said earlier in the chat.

**How to forget.** `brain forget` is a command that you type; assistants get no tool for it. **Without `--yes` it only lists what would go: each file, line and text. With `--yes` it removes exactly that list, or refuses if your notes changed since you looked.** It takes whole sentences, list items, messages, and every section whose heading holds the name, so read the list. Afterwards it searches your notes and the index and names every place where the thing still stands, such as a file name or a file that is not Markdown. A number counts only whole: 1234 is not found in 12.34 or in 555-1234. What was found and removed is also left out of chats that are kept in the next seven days; a search that found nothing leaves out nothing.

**The copies.** Before a note changes, the whole file is copied to a folder outside your notes, and the command prints where. The thing still stands there as plain text, and any program that runs as you can read it. Brain never deletes these copies. When you are sure, delete that folder yourself.

**What neither can reach.** Claude Code keeps its own copies of your chats in `~/.claude/projects`, secrets included. Brain does not touch them, nor backups, synced copies, the git history of your notes, or files such as .docx and .zip. Delete those yourself.

**Does it help?** One run on 40 invented people, 160 forms to fill in from what they had said in earlier sessions, with Claude Haiku 5.5 as the assistant:

| System | Forms right | Secrets in the files (of 12) | Tokens per question | Seconds per question |
| --- | ---: | ---: | ---: | ---: |
| Paste every chat into the prompt | 86% | 12 | 14,753 | 2.0 |
| **Brain with `brain keep`** | **79%** | **1** | **9,548** | **4.3** |
| Hatchery | 78% | 12 | 19,162 | 5.1 |
| Mem0 | 77% | 12 | 16,448 | 2.6 |
| Linked note files | 49% | 0 | 20,756 | 4.1 |
| SQLite search | 49% | 0 | 12,398 | 4.1 |
| Brain before 0.3.0, SQLite's ranking | 42% | 0 | 9,491 | 4.0 |
| Brain before 0.3.0 | 40% | 0 | 8,930 | 4.0 |
| No memory | 1% | 0 | 1,348 | 2.1 |

The lead over earlier Brain is clear (+39 points, likely between +30 and +48). The gaps to pasting, Hatchery and Mem0 are not settled. The other systems filled in the same forms between December 24 and 26, on a quieter machine, so don't compare the seconds. The run used the build of December 26, before `brain keep`, the secret filters and `brain forget` were changed for this release; the released version has not been run on these forms. Invented people are not real users.

## Benchmarks

| Benchmark | Brain | Comparison | Brain run and report |
| --- | ---: | ---: | --- |
| Quora · warm median | 0.261 ms | PISA 0.229 ms | [Dec 11, 2026 · i7-11800H](REPORT.md) |
| Quora · warm p99 | 1.723 ms | PISA 1.493 ms | [Dec 11, 2026 · i7-11800H](REPORT.md) |
| Quora · queries/s with 16 clients | 7,265 | PISA 3,328 | [Dec 11, 2026 · i7-11800H](REPORT.md) |
| Quora · exact rankings | 1,000/1,000 | Brain reference reader | [Dec 11, 2026 · i7-11800H](REPORT.md) |
| LongMemEval-S · all required sessions in top 5 | 94.28% (346/367) | gbrain A2 95.91% (352/367) | [Dec 10, 2026 UTC · i7-11800H](MEMORY-RESULTS.md#longmemeval-s) |
| LoCoMo · fractional turn recall@5 | 68.45% | SuperLazy 79.3% | [Dec 10, 2026 UTC · i7-11800H](MEMORY-RESULTS.md#locomo-10) |

Brain’s optimized BM25 reader handled more concurrent queries per second than PISA, but PISA was faster on single queries. These warm measurements exclude CLI startup. See [CLI measurements](benchmarks/RESULTS-cli.md) for timings that include it.

Brain trailed gbrain on the same 367 LongMemEval-S questions. gbrain’s own full run has 451 of 470, 95.96%. SuperLazy reported higher recall on a different sample of 1,536 questions, compared with Brain’s 1,303 held-out questions. These two rows are the best separate profile for each benchmark. The ranking behind the MCP tool `recall` is one for both, with 344 of 367 and 71.94%; these two were measured on the ranking itself, with vectors from `brain embed`, not through the server. [Results](MEMORY-RESULTS.md)

In an agent test on 453 held-out tasks, with the same tool around both rankings, Brain passed 309 and plain SQLite search 296. That is no clear lead: the 95% range of the difference is −3 to +30. Brain used 17,747 tokens a task and SQLite 23,690, but that saving is not all ranking: SQLite kept its weak matches while Brain left them out, and Brain had loaded its model beforehand. Its matching step peaked at about 37 MB of memory in that test version, without the model. [Results](bench/dolphin/RESULTS.md)

A later test on 1,356 tasks with one agent model (Claude Haiku 5.5) compared three set-ups: read-only Brain before its latest fixes, a SQLite control around the same tool, and linked note files. **Brain used 22.1% of the tokens of the files and had the highest score for right answers against time and tokens (23.43, SQLite 21.60, files 7.66), while SQLite had seven more right answers (957, Brain 950, files 949).** The formula was fixed beforehand; its times were sampled on 47 tasks, and 17 of the 82 histories had no vectors. [Results and limits](bench/first/RESULTS-FIRST.md)

part of Drumlin Commons · installs and custom builds: [drumlinlabs.si](https://drumlinlabs.si/?ref=github-brain)
