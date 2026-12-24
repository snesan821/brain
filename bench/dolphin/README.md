# Applying memory in DolphinBench

[December 21 results](RESULTS.md) include 600 tasks for Brain, SQLite
and apps alone, plus 400 held-out tasks for local gbrain. Graded locally.

Run `python3 bench/dolphin/report.py` from the repository root to recompute
[the CSV](chart.csv) and [JSON](results.json) from [task receipts](tasks.jsonl)
without a model, downloads or notes. A row marked partial covers only its
recorded tasks. Compare like splits and task IDs. Exclude development from
all final totals. The chart distinguishes local actions (`final`), development
(`pilot`), [other harnesses](published.csv) (`published`), complete session
retrieval (`retrieval`), recall fractions (`recall`) and Quora timing
(`speed`). Filter on stage first. The two effective scores have different
numerators. A blank means unchecked or inapplicable.

The newest comparison, on 453 tasks held out from agent development, is at the top of the
[results](RESULTS.md) with its commands. `people.py` builds
new people, `seal.sh` encrypts a set until its run with a key on the same machine, and each run keeps a copy of the memory code it used in
`build/STAGE/code`.

The comparison before it used the Claude command line too. `run.sh` prepares the
release and starts a run. `--agent codex` runs the same arms with the
original GPT-5.6 Luna agent and GPT-5.6 Sol judge, in new stage names:

    bash bench/dolphin/run.sh held --people morgan alex --limit 800
    bash bench/dolphin/run.sh confirm --agent codex --people morgan alex --limit 800
    python3 bench/dolphin/paired.py --collect held

`--limit` counts agent starts over all stages with the same first word. The
Codex path in this version has not been run yet.
The older Codex, gbrain and apps-only runs described from here on used
earlier code. [older-runs.patch](older-runs.patch) turns the public commit
`8c77d1c` into that code:

    git worktree add ../brain-older 8c77d1c
    git -C ../brain-older apply "$PWD/bench/dolphin/older-runs.patch"

The [protocol](PROTOCOL.md) and commit times in it name commits of the
development branch, which a release does not contain.

## What the last comparison does not show

Both arms of the December 22 rematch had the same tool, and three things
still differed. SQLite kept its weak matches, while Brain left out every
passage that scored under 60% of its best one. Only Brain marked passages
under 80% as background. And Brain's server loaded its model
when it started, as `brain mcp` does, so that the first search did not wait
for it. Brain's quarter fewer tokens are therefore not all ranking.
Comparing a question with the vectors took about 37 MB of memory at its
peak in that code, without the model and Python. It takes about 20 MB since.

The ignored `build/` tree holds upstream, the separate MCP environment,
per-persona SQLite files and hashes, app state and calls, agent event logs,
task totals and grader responses. Keep it private. A completed invocation
resumes from disk. On interruption inspect the task's `started` marker and
events for delivery before doing anything else. The runner refuses to
replay an uncertain interaction. Run `python3 bench/dolphin/report.py --collect`
to replace the receipts with the completed local rows.

## Differences between arms

Both memory arms read the same SQLite bytes. The importer stores the
released user text, source sequence and timestamp verbatim. It ignores
labels, generator metadata and fact links. Plain SQLite runs one OR search
over the batch with FTS5 BM25, porter stemming and stable row ties. Brain
also searches each topic separately, adds the newest dated match containing
all its terms and interleaves distinct passages by rank before sorting by
date. This can surface a terse revision. A newer mention alone does not
establish a correction. Both arms can read neighboring IDs in source order.
The third arm gets only the simulated apps. Simulated app state is reset
for each task. Search timings cover the in-process recall query through row
materialization, excluding nearby reads, startup and transport.

That Brain arm is gone from the current code. For your own notes, use the MCP tool `recall`.

## Grading and costs

The controller uses the [release](https://github.com/mem0ai/dolphinbench/tree/81cb6f8405b40a9e76089cef650806a80af06ea2)
from September 23, 2026. It authenticates input files against the release
manifest and uses its test loader, Runner app setup, repair server, logged
app actions and tool-trace grader. Only the dated request goes to the agent
as a user message. No checks, expected calls or grade data enter its tools.
Each semantic judge batch contains at most four tasks from one arm and
persona. The official grader constructs eligible action prompts during
a discarded discovery pass. GPT-5.6 Sol sees separate cases in one JSON array.
The grader replays actual verdicts and validates each check ID. Sharing a
judge context may affect results. These are **graded locally**.

[GPT-5.6 Luna](https://developers.openai.com/api/docs/models/gpt-5.6-luna)
high effort is priced at $0.20 per million uncached input tokens, $0.02
cached, $0.25 cache writes and $1.20 output. [GPT-5.6 Sol](https://developers.openai.com/api/docs/models/gpt-5.6-sol)
medium grading is excluded. Prices checked December 21, 2026. Estimates use
the ordinary rate on each turn total. Totals aggregate multiple requests,
so they cannot identify an individual request above the long-context
threshold. Cache hits and reasoning are already in the reported totals.
[Scoring protocol](PROTOCOL.md) was committed before the pilot.

## Why these runs cannot be submitted

Hatchery's [December 2 report](https://hatchery.build/blog/the-bitter-lesson-for-agent-memory)
and December 3 [importer](https://github.com/clavia-labs/agent-memory-benchmarks/blob/69d7a69018ba955dbdb06103ea4edf31445393f8/benchmarks/dolphinbench/run_log.py#L45-L75)
feed dated raw events to [Tardigrade](https://github.com/clavia-labs/agent-memory-benchmarks/blob/69d7a69018ba955dbdb06103ea4edf31445393f8/benchmarks/dolphinbench/log.ts#L327-L380).
This explains $0 model ingestion. Its SQL and FTS5 tools differ from the
SQLite control here. Both raw import methods skip the fresh agent exchange
required by the [contract](https://github.com/mem0ai/dolphinbench/blob/81cb6f8405b40a9e76089cef650806a80af06ea2/docs/DRIVER_CONTRACT.md)
and [reference evaluation](https://github.com/mem0ai/dolphinbench/blob/81cb6f8405b40a9e76089cef650806a80af06ea2/docs/CANONICAL_EVALUATION.md).
An official run needs 13,539 history conversations with normal hooks,
frozen verified memory, 600 fresh tasks, complete per-response usage and
tool transcripts, the Azure GPT-5.6 Sol medium grader, phase costs and a validated
two-file ZIP. Codex turn totals cannot substitute for per-response usage.
At GPT-5.6 Luna rates the 1,500,265 history text tokens alone cost about $0.30
assuming uncached input. Prompts, replies, tool calls and Azure grading are
additional. Total official cost is unchecked.

## Published comparisons

Run `python3 bench/dolphin/published.py` to regenerate the numeric task
table and recompute the two comparable published totals. [Hatchery's
archive](https://huggingface.co/datasets/clavia-labs/agent-memory-benchmarks/tree/560efcf30a39b87dbbcbe9a32c0e45468984f6f7)
(December 3) contains GPT-5.6 Luna audit and grade records. [Graphon's archive](https://github.com/mem0ai/dolphinbench/pull/12)
(November 4) records assistant usage, checks and task durations.
[Graphon's cost note](https://github.com/sphillips-graphon/dolphinbench/blob/submission/graphon-v1-20261103/docs/submissions/graphon-v1-20261103.md)
says there was no agent ingestion model. Its subscription allocation
and 655 Graphon answer calls are in cost. The token counts of those
separate answer calls are unchecked. Its published score is conditional
on the visible agent and ingestion token boundary. Its prompt was tuned
on public test failures. These are cross-harness comparisons. Rates,
machine load, call batching and agent overhead differ.

December 21 inspection of the official Hermes release found task time
and cost fields with no inclusive usage in the exported transcripts.
[Bilinc's November 25 release](https://huggingface.co/datasets/atakanelik34/bilinc-dolphinbench-results/tree/e31ecdabb96873bf6272053609a3d4d58392b973)
supplies grades. [Supermemory's report](https://supermemory.ai/research/dolphinbench/)
supplies time and cost. Their full token totals are unchecked.
Passes per reported dollar is a post-pilot measure. Cost scopes include
different services. Hatchery and Brain both use raw import.

## gbrain and the separate session test

`bash bench/dolphin/gbrain.sh` prepares [gbrain at 3ea8190](https://github.com/garrytan/gbrain/tree/3ea8190929d1f83f6acae76b472099d510378aeb)
(December 21, 2026). Its pinned PGLite engine runs in memory with a
private home. The adapter inserts one page and one full chunk per input,
sets the text projection revision and calls its own searchKeyword with
OR fallback. No embeddings or answer model. The action arm uses one
immutable persona history, a local socket with query and limit only, and
the same two MCP tools as Brain. In the older code (see above), after the paired comparison, run
`bench/dolphin/build/env/bin/python bench/dolphin/gbrain_arm.py` then
`python3 bench/dolphin/report.py --collect`. Allow up to 500 additional
invocations for this arm within the overall ceiling.

To reproduce the session comparison, first run the LongMemEval-S recipe
in MEMORY-RESULTS.md with `bench/dolphin/build/memory` as its work directory,
adding `--receipts` to save anonymous metrics. Run
`bash bench/dolphin/retrieval.sh` then
`python3 bench/dolphin/retrieval_report.py --collect`.
This additional pass captures ordered session IDs and token counts absent
from the original retrieval benchmark. Each store sees only one question's
history. Brain uses its existing Rust Potion plus MiniLM session-wide-75
profile, with query subprocess startup included. SQLite and gbrain index
one complete session per record. All receive the original question.
The timer ends when each returns its ranking. All hand back the same
format of complete top-five sessions for the registered token count.

## Exact BM25 on BEIR Quora

Use the prebuilt release command in [REPORT.md](../../REPORT.md) and the
[registered splits](../../SPLITS.md). The December 21 run used CPUs
3, 4, 11 and 12 of a laptop with an Intel i7-11800H. The first trio had three unusually fast
PISA medians below the registered control band. The second trio qualified
3/3 after cooling and waiting for load. [Raw passes](speed-runs.csv),
[pair medians](speed.csv) and [score parity](parity.json) include the
rejected trio where applicable. Median of the second trio's pair medians
gave 7,759 queries/s for Brain and 3,306 for PISA at 16 clients.
PISA won all three serial comparisons. Brain's single-query median was
0.256260 ms and PISA's was 0.222177 ms. This is in-process keyword
search on Quora. It excludes the agent and its memory tools.

## Additional retrieval check

The [BEAM release](https://huggingface.co/datasets/Mohammadta/BEAM/tree/3205395e897e7318c7b094ef4e6047b9b82dbb03)
from Mohammad Tavakoli and colleagues (January 30, 2026,
[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)) provides
source chat IDs for many of its probes. After the LoCoMo setup run
`bash bench/dolphin/beam.sh` and `python3 bench/dolphin/report.py`.
The extra `beam` chart rows show the mean fraction of referenced messages
in the first five or 25 distinct hits, scored once per question. The
adapter removes inline plan indices, stores one turn per note, and uses
the original time anchors. Only conversation text and dates go into the
index. It flattens nested ID lists and excludes probes without IDs or
with an ambiguous reference. The 100K and 500K files use the existing
LoCoMo turn-anchored profile and SQLite BM25. The 1M file was checked
for ID coverage and deferred before scoring because of the time budget.
No answers were generated or graded. The [derived BEAM metrics](beam.jsonl)
are available under the same license.

| File | Scored / total | Brain recall at 5 | SQLite at 5 | Brain at 25 | SQLite at 25 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 100K | 355 / 400 | 43.88% | 37.10% | 64.70% | 56.23% |
| 500K | 629 / 700 | 39.26% | 32.76% | 58.41% | 49.96% |
| Combined | 984 / 1,100 | 40.93% | 34.32% | 60.68% | 52.22% |

The 116 exclusions had no listed source messages. Each scored record
contains the number of distinct referenced messages and the number
retrieved at each cutoff. These are evidence recall measurements across
55 conversations. BEAM's answer quality remains unchecked.

The [LongMemEval-V2 release](https://huggingface.co/datasets/xiaowu0162/longmemeval-v2/tree/f152293)
occupies 7.12 GB, over the job's entire disk budget. Its
[schema](https://huggingface.co/datasets/xiaowu0162/longmemeval-v2/blob/main/SCHEMA.md)
specifies candidate histories and answer checks without labeled evidence
IDs. [Memora](https://github.com/geniesinc/Memora/tree/a6493188efc836d6511ed5e4163fe3ba87da30ff)
uses OpenRouter for model evaluation. Neither ran here. Sources checked
December 21, 2026.
