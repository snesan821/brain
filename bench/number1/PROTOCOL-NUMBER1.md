# Which memory tool is number one, on new tasks · protocol, December 22, 2026

Written and committed before the first scored run. Pilot runs used other histories and tasks, which are thrown away.

## Question and measure

**Effective passes per 100** = 100 × passes / (tasks + total agent seconds / 30 + total agent tokens / 10,000), as registered on
December 21. All tasks together. Tokens are input (cache reads and writes counted once) plus output with thinking, over all
models of a run. Seconds run from the start of the agent's process to its end, with the start of a local memory server. Checked
from the raw records of the last rematch: Brain 22.18, SQLite 17.79, difference +4.39 (95% +3.23 to +5.60 by task, +3.20 to +5.63
by person).

**"Number one"** = the highest score, a 95% range of the difference that stays above zero against every tool that ran, by task and
by history, and passes not worse than the best rival by more than 3 in 100 (the observed rate).

Against a tool that ran on all tasks the comparison uses all tasks. Against a tool that ran on the registered subset it uses
the subset, for both. "Best rival" for the 3-in-100 rule is judged the same way, tool by tool.

Second version of the score: loading is charged too. The seconds and language model tokens spent on loading the histories are
added to the tool's totals. Shown beside the main one. Loading seconds were measured on a crowded machine.

Also reported: passes, tokens, seconds, loading cost, every source by itself, and the order when either weight is halved or doubled.
If the winner depends on the weights, the first lines say so.

## Tasks: 413, seed 1222, `tasks.jsonl` sha256 `fac6ec4f40077ed20ec2f48ba75430a24a9aa30d1144569dff9a771c733bd5ee`

| Source | Version, licence | Histories | Tasks | What it covers |
| --- | --- | --- | ---: | --- |
| [Memora](https://github.com/geniesinc/Memora) | a649318, Apache 2.0 | 4 people, one month, about 620 chats each | 60 | todo lists, notes and mails, sums over a month, recommendations; much was changed or deleted later |
| [EverMemBench-Dynamic](https://huggingface.co/datasets/EverMind-AI/EverMemBench-Dynamic) | a6b210a3, Apache 2.0 | 1 company, 723 group chat days in 2025 | 130 | single facts, several joined, dates and durations, rules, traps, changed rules |
| [PersonaMem-v2](https://huggingface.co/datasets/bowen-upenn/PersonaMem-v2) | ed956dea, CC BY 4.0 | 15 people | 75 | preferences mentioned in passing; choose the reply that fits |
| Public work notes in Markdown | [Rust leadership council](https://github.com/rust-lang/leadership-council) and [Rust project goals](https://github.com/rust-lang/rust-project-goals) (MIT or Apache 2.0; MIT), [OpenJS council](https://github.com/openjs-foundation/cross-project-council) (MIT), [Bitcoin Optech](https://github.com/bitcoinops/bitcoinops.github.io) (MIT) | 4 folders | 148 | single facts, changes, dates, joined facts, and 37 questions whose answer is not there |

Licences were read in the repositories and dataset cards on December 22.

**Never used for Brain.** A search of all branches of Brain's repository, its benchmark records and results for each name finds
LongMemEval-V2 and Memora only in lists of published scores ("No local measurement"), and none of the other sources. BEAM 1M, one of
the suggested sets, *was* used (168 tasks on all 35 of its histories, twice), so it is left out. LongMemEval-V2 is left out because its histories
are screenshots and page trees of 1.2 GB. MemoryAgentBench's changed-facts part is a list of invented one-line facts with known
wrong answers, so it is left out. GroupMemBench was built and dropped before any scored run: 30,000 short messages were a third of everything to index.

**Drawing** (`corpora.py`): Memora people, the EverMemBench company, PersonaMem people and questions come from Python's `random` with seed 1222.
Memora: six drawn, the last two dropped before any scored run because of indexing time; all 15 questions of each. EverMemBench: 26 single,
22 joined, 22 dates, 20 rules, 16 traps, 24 changes; its style and job-title questions are left out as they are not about memory.
PersonaMem: five questions of each person. Its kinds "ask to forget" and "sensitive info" are left out, because there the reply that
uses nothing is right and an agent without memory wins. Its first message, which is the whole persona, is removed. It has no dates, so every eight
messages count as one day.

**Work-note questions** (`noteqs.py`) are ours. Notes, or items that several notes mention, are drawn at random. Claude Sonnet 5.6 writes a
question from those excerpts. Claude Sonnet 5.6 then reads the *whole* folder in parts and lists every passage that bears on the question, and
the expected answer must stand against all of them ("not there" must be true of the whole folder). Questions that Claude Haiku 5.5 answers
without notes are dropped. No search tool takes part. A hash order fills quotas per kind.

**Histories** are written once as plain dated Markdown, one note per conversation, chat day or document. Every tool gets the same text.

## Tools

| Arm | Version | How it is set up | Runs on |
| --- | --- | --- | --- |
| `brain` | 66924cf, frozen, installed with pip from that commit with its `mcp` and `hybrid` extras | `brain index`, `brain embed`, its own `brain mcp` with all reading tools; its `read_only` setting hides the writing ones | all |
| `sqlite` | the matched control | the same server, texts, inputs, index and limits; the ranking is SQLite's BM25 as in the last rematch (`arms/sqlite.py`) | all |
| `files` | Claude Code's own Glob, Grep and Read in an Obsidian-style vault | dated notes, links to the note before and after, an index note, maps per month or day for large vaults. Practice from [claude-obsidian](https://github.com/AgriciDaniel/claude-obsidian), [obsidian-second%2Dbrain](https://github.com/eugeniughelbur/obsidian-second%2Dbrain) and [obsidian-mind](https://github.com/breferrari/obsidian-mind) (17,281, 5,763 and 5,617 stars). The last one also recommends a separate search program; plain files are tested without it | all |
| `gbrain` | v0.60.879.0 (3ea8190), current release | PGLite with free local embeddings (nomic-embed-text; loading used the graphics card), its own MCP server over local HTTP, surface `starter`, read-only token. In the pilot this passed 26 of 32 against 15 with its narrower tool list. Weaker than intended: its default embeddings and reranker are paid services | all |
| `hatchery` | agent-memory-benchmarks 69d7a690 | their own code: raw log in SQLite with full-text search and four tools, SQL among them. Output cut at 12,000 characters a call instead of 32,768 | all |
| `mem0` | mem0ai 2.2.1, open source | Haiku 5.5 extracts facts, its default local embedder gte-large, hybrid search. Its official server is cloud only, so a thin wrapper has its read tools. Weaker than intended: larger batches (up to 20,000 characters of one day a call) than in Mem0's own benchmarks | subset |
| `hindsight` | 1.4.1, released today | Haiku 5.5 extracts facts and observations, bge-small, its own MCP server with `recall`. Its reranker setting is in the amendment | subset |
| `cognee` | 1.6.17, open source | Haiku 5.5 builds the graph, SQLite, LanceDB and Ladybug, `recall` that returns context. Weaker than intended: 15,000 characters a call instead of one chunk, bge-small instead of its new default embedder, no model-written answers, 5 results instead of 15 | subset |
| `none` | | no memory tool: the floor | all |

**The subset**, chosen by size and draw order before any scored run, because loading needs a model call for every few thousand characters:
the first Memora person drawn, the first five PersonaMem people drawn, and the two smaller note folders (OpenJS, project goals): 114 tasks.

Not run: Bilinc 2.7.7 and Graphon are hosted only and need an account. Supermemory's free server needs a paid model interface for its
memory, and its search-only mode did not finish loading a test history on this machine. Honcho 3.9.0 works on three small
histories, but its loading of the subset was stopped after an hour, when not even two histories of 160,000 characters were done (embedding on
a crowded processor). Graphiti 1.0.1 (Zep's
open part) works, but took 605 model calls and 42 minutes for one small history of 160,000 characters, so about 12,000 calls for the subset alone.
Letta's current product keeps memory that an agent writes itself; that step accepts only a network model interface, and what is left without it is
a keyword search over the raw chats, which would not be a fair Letta.

Telemetry is off in every tool. Only this public test data goes in.

## Runs

- Agent: Claude Haiku 5.5 (`claude-haiku-5-5`), Claude Code 2.1.326, headless, medium effort, one system text for all arms (`SYSTEM` in `run.py`). The files
  arm gets a paragraph on the vault in the place of a tool description. MCP tools are all named `memory`. Time limit 600 seconds.
- Two blocks, because loading takes hours: first the 299 tasks outside the subset with the six arms that run on everything, then the 114
  tasks of the subset with all arms. Inside a block all arms and tasks run in one shuffled order (seed 1222), so arms are always compared side by side in time. Up to 12 at once, 24 while the load of the machine is under 20.
- Text a call may return: Brain and SQLite 12,000 characters by their own limit; other tools get their own limit parameter set near that if they
  have one and exceed it by default; otherwise their defaults.
- A run without a complete answer is kept and started once more, for any arm. If it fails twice the task counts as failed, with its seconds. If the service asks for a pause,
  the run waits 20 minutes and starts again; that is no crash of the arm. Every try is kept.
- At most 6,000 agent starts.

The settings of the subset's tools are still being tried on the pilot histories while the first block runs. They are fixed in an amendment
below before the first run of the second block. No run is graded before that amendment is committed.

## Grading

- PersonaMem and the multiple-choice part of EverMemBench: the letter, without a judge.
- Memora: its own yes/no checks, judged by Claude Sonnet 5.6 in one call for each reply, and its own score FAMA. A task passes at FAMA ≥ 0.6. The
  mean FAMA and the results at 0.5, 0.75 and 1 are shown too.
- The rest: Claude Sonnet 5.6 compares the reply with the reference (`JUDGE` in `grade.py`).
- The judge does not see which tool answered or that there are several. Links, paths, cites, ids and tool names are removed from every reply first.
- I read at least 60 grades across the tools and report how often I disagree. My reading changes no grade.

## Ranges and later parts

- 10,000 resamples with seed 1222, the same for all arms, by task and by whole history (24 histories).
- Second agent model: Claude Sonnet 5.6 as the agent, on 120 tasks drawn at random in proportion to the sources (seed 1222), with the three
  tools that score highest among those that ran on all tasks. The judge stays the same.
- Nothing about Brain, the prompts, the tasks or the judge changes after the first scored run.
- If Brain is not first: causes from the records, then small trials on the pilot histories only. The closed test is not scored again.

## Amendment before the second block · 15:36, no scored run graded yet

Block one ran from 14:18 to 14:49: 1,794 runs, none crashed. Pilot results on 20 throwaway tasks fixed the settings below.

- **Hindsight.** Its default reranker took two to seven minutes a question on this processor while it was also loading. Pilots (passes of 20, tokens, seconds, combined):
  FlashRank with 3,000 tokens of facts 10, 34,938, 49.9, 8.12; FlashRank with 750 tokens 7, 17,967, 63.0, 7.15; **no reranker, rank fusion only ("RRF only" in
  its docs), 3,000 tokens 10, 34,820, 16.2, 9.95**; FlashRank with six threads 7 of 17, 97.8 s, 5.64. The best one runs. Its answers are therefore longer than
  12,000 characters. Weaker than intended: no reranker, because there is no graphics card for it.
- **Mem0** and **Cognee** run as described above.
- Block two: 114 tasks × 9 arms (`none files brain sqlite gbrain hatchery mem0 hindsight cognee`), one shuffled order.

## Second look, registered at 16:01 after the first results were seen

**The registered test is closed.** All 2,820 runs finished, none crashed. Brain has the highest score on all 413 tasks and on the subset, and its range is above zero
against SQLite, Hatchery, gbrain, plain files and no memory. On the 114 tasks of the subset it is not above zero against Mem0 (18.74 against 18.31,
−2.47 to +3.57) and Cognee. **So by the registered rule Brain may not be called number one.** Nothing below changes that verdict.

114 tasks are few for that question. Mem0 and Cognee therefore also load the EverMemBench company and the two remaining note folders (Rust leadership
council, Optech): 204 tasks of the same list. Then `brain`, `mem0` and `cognee` run on them side by side in one shuffled order, with Brain
running a second time. Settings, prompts, judge and measure are the same. The result is shown by itself and pooled with the subset (318 tasks), and always as a second
look that was added because the first range was wide. The Memora and PersonaMem histories that are left are not added: they need about 500 more
calls for few tasks.

The run with Claude Sonnet 5.6 as the agent uses `brain`, `sqlite` and `hatchery`, the three highest of the arms that ran on all tasks.

**A fault found while reading grades, 16:10.** Eight work-note tasks (`n-goals/10` to `/15`, `/32`, `/34`) ask for the date of a write-up. The files of that folder
carry no date. The loader gave them 1 December 2026, and that made-up date is the expected answer. It reached the agent only through tools that got it
as data (Hatchery, Mem0, Hindsight, Cognee) or through the vault's index. Brain, SQLite and gbrain read the files and could not know it. The tasks stay in the registered result, as the rules
say. Every table is also shown without them.

**Second look narrowed, 16:15, before any of its runs.** Mem0 takes about a minute a call on the company chats, and Cognee competes for the same
processors. Cognee is taken out of the second look. `brain` and `mem0` run on those of the three histories that Mem0 has loaded completely by 19:30.

**Cut-off moved to 20:45**, written at 17:12 before any run of the second look: the company chats load slower than expected and there is time.

**Two blocks**, written at 18:02 before the first run of the second look: the two note folders are loaded and run now (74 tasks). The company chats follow as a block of
their own if they are loaded by 20:45.

**Company chats not run for Mem0**, 18:32: 120 of 255 loading calls were done after two and a half hours, at 0.75 a minute, so it could not be ready by 20:45. Loading was stopped. The second look is the 74
tasks above. No further tasks are added: going on until a range suits somebody would prove nothing.
