# Brain

Brain searches local Markdown notes for you and your coding agent. It returns ranked passages with file paths and line numbers so you can open the source.

## Install

Choose one installer. The Python package includes the MCP server with the `mcp` extra.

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

## Benchmarks

| Benchmark | Brain | Comparison | Brain run and report |
| --- | ---: | ---: | --- |
| Quora · warm median | 0.261 ms | PISA 0.229 ms | [Dec 11, 2026 · XPS](REPORT.md) |
| Quora · warm p99 | 1.723 ms | PISA 1.493 ms | [Dec 11, 2026 · XPS](REPORT.md) |
| Quora · queries/s with 16 clients | 7,265 | PISA 3,328 | [Dec 11, 2026 · XPS](REPORT.md) |
| Quora · exact rankings | 1,000/1,000 | Brain reference reader | [Dec 11, 2026 · XPS](REPORT.md) |
| LongMemEval-S · all required sessions in top 5 | 94.28% | gbrain A2 95.91% | [Dec 10, 2026 UTC · XPS](MEMORY-RESULTS.md#longmemeval-s) |
| LoCoMo · fractional turn recall@5 | 68.45% | SuperLazy 79.3% | [Dec 10, 2026 UTC · XPS](MEMORY-RESULTS.md#locomo-10) |

Brain’s optimized BM25 reader handled more concurrent queries per second than PISA, but PISA was faster on single queries. These warm measurements exclude CLI startup. See [CLI measurements](benchmarks/RESULTS-cli.md) for timings that include it.

Brain trailed gbrain on the same 367 LongMemEval-S questions. SuperLazy reported higher recall on a different sample of 1,536 questions, compared with Brain’s 1,303 held-out questions.

part of Drumlin Commons · installs and custom builds: [drumlinlabs.si](https://drumlinlabs.si/?ref=github-brain)
