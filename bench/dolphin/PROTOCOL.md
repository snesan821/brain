# DolphinBench local protocol · 2026-12-21

*Commits and revisions named here belong to the development branch. A release squashes them, so they mark the
order of events and cannot be checked out. [README.md](README.md) says how to get the older code.*

**Effective passes per 100** = 100 × passes / (attempted tasks + total agent
seconds / 30 + total agent and ingestion tokens / 10000). Each 30 seconds
or 10,000 tokens costs one extra task in the denominator, so equal budgets
reward more successes and equal successes reward cheaper, faster runs.

These are fixed units, chosen before any task scores. Charge all tasks,
including failures. Count input including cache hits once, and output
including reasoning once. Measure elapsed task time from app setup through
the final response including retrieval and subprocess startup, excluding
grading, queueing and offline indexing. Sum across workers. Use linear
interpolation for latency percentiles. Show raw accuracy, time and volume
alongside this score. Infrastructure errors remain incomplete.

Use released order, Riley 001–010 then through 040 for development.
Freeze before accessing Morgan or Alex tests. Report each persona, held-out
Morgan + Alex and all three separately. Use fresh conversations and reset
apps. Only the dated request, simulated app tools and, where applicable,
read-only search over that persona's history reach the agent. No gold data
goes into memory. Raw import costs zero model tokens. This deliberately
departs from the official conversation-per-message ingestion contract.
Use the released app runtime, check logic and judge prompts with local
Codex transport. Label results **graded locally**. No paid endpoints.

## Freeze after Riley 001–040

Keep the read-only raw representation, query limits, all-term newest
inclusion, rank interleaving and BM25 control from the pilot. Keep GPT-5.6 Luna
at high effort and the GPT-5.6 Sol batch grader at medium. For every final arm add the same
prompt advice on concise targeted searches, preserving exact qualifiers
and making references intelligible on their own. Schedule six slots with
grading as groups of four complete. Prioritize paired held-out memory runs,
then no memory, then fresh Riley for all arms. Never fold pilot scores into
the final table. Code at this commit controls all held-out comparisons.

## Retrieval variant · registered after the Riley pilot

On the same 367 scorable LongMemEval-S test questions, **effective complete
retrievals per 100** = 100 × questions with all gold sessions in the top five
/ (questions + summed search seconds / 30 + summed returned tokens / 10000).
Use all questions, including failures. Time query execution including any
query encoding and reranking, excluding one-time model and index setup.
Hand back the first five distinct sessions in rank order as compact JSON
arrays of source ID, ISO date and complete speaker-prefixed turns. Count
their UTF-8 text using tiktoken o200k_base, once per question. No answer
model or generated text. Use the existing session-wide-75 profile, SQLite
BM25 and gbrain's local keyword search, all over the same session inputs.
Preserve each question fingerprint, order of IDs, correctness, query time
and token count. This is a retrieval score, separate from action scores.

Published action results qualify for the original metric only with
inclusive token totals and summed durations on the same scored tasks.
Also show passes / reported USD, added after the pilot. Keep the spending
boundary and harness visible. A median cannot stand in for total time.

# One recall call · 2026-12-21, 17:27

Everything above describes the earlier runs with the Codex agent. The runs
below use Claude Haiku 5.5 (`claude-haiku-5-5`, medium effort, `claude -p`,
no built-in tools, at most four at once) and are compared only with each
other. The judge is Claude Sonnet 5.6 with the released check logic and
prompts, one call per released prompt. The score, its units and the way time
and tokens are counted are unchanged. All arms share one agent prompt
(`AGENT` in `run.py`). How to use a memory tool is written only in that
tool's description, so advice that used to be in the shared prompt moved
into the SQLite tool's description. Jobs run in random order, seed 1221.

## What Riley's recorded runs showed

The released facts name the message each task depends on. Over Riley's 200
recorded tasks, Brain's first search returned every such message for 53
tasks and SQLite's for 115. After all searches it was 109 and 156. Of
Brain's 50 failures, 38 never saw at least one needed message, and 12 saw
everything and wrote it down wrong or incompletely. For SQLite's 27 failures
it was 17 and 10. The SQLite arm had no SQL tool. Both arms had the same two
tools and returned the same number of results. The difference was ranking:
Brain ranked each topic alone and took turns between topics, which filled the
list with messages that match one topic, while SQLite scored all words
together, which favors messages that match several.

## Design

One tool, `recall`. The agent passes the request word for word and a few
topics. All words are scored together in one BM25 query, and a word found in
both the request and a topic counts twice. Column weights of 3 lower the
weight of repeated words, so a message matching more of the request wins.
Days, months and years named in the request raise messages from that time.
`since` and `until` restrict the period. `open` reads messages with their
neighbors.

## Learning round 1

Riley 001–050, arms `sqlite`, `sql` (raw read-only SQL over the same store),
`brain-a` (10 full results) and `brain-b` (8 full, 12 cut to one line).
Rule: the SQLite control for all later runs is whichever of `sqlite` and
`sql` has the higher combined score here. The Brain variant to develop is
the one with the higher combined score.

    cd bench/dolphin && build/env/bin/python run.py learn-1 --arms sqlite sql brain-a brain-b --tasks 1-50

Result, run 17:28–17:44. The `sqlite` tool stays the control: 39 of 50 passed, 23,104 tokens and
12.4 s per task, combined 20.95. Raw `sql` passed 33 with 87,750 tokens,
combined 6.36. `brain-a` passed 40 with 19,828 tokens, combined 23.38.
`brain-b` passed 39, combined 20.26. The one-line tail is dropped.

## Learning round 2 · 2026-12-21, 17:46

Two changes to the Brain arm, from reading Riley transcripts. Follow-up
searches repeated messages already shown, so a follow-up now returns only
unseen messages and names the others by cite. Agents called the user "the
author" because nothing said who "I" is, so the first result starts with the
name that most sign-offs carry, when one clearly leads. Arms `sqlite`,
`brain-e` (10 results) and `brain-f` (16 results) on Riley 051–100.
Rule: take the size with more passes over 051–100. On a tie take the higher
combined score.

    cd bench/dolphin && build/env/bin/python run.py learn-2 --arms sqlite brain-e brain-f --tasks 51-100

Result, run 17:46–17:57. `brain-e` passed 38 of 50, `brain-f` 36, `sqlite`
31. Combined 23.16, 20.77 and 15.88. Ten results is the size.

## Learning round 3 · 2026-12-21, 17:57

Seven of `brain-e`'s twelve failures stopped after one search with a needed
message missing. `brain-g` differs only in the tool description. It drops
"one call normally finds everything" and asks the agent to check the results
against each part of the request and search again for a missing part.
Riley 101–200. Rule: take the wording with more passes. Within two passes of
each other, take the higher combined score.

    cd bench/dolphin && build/env/bin/python run.py learn-3 --arms brain-e brain-g --tasks 101-200

Result, run 17:58–18:12. Both wordings passed 79 of 100. `brain-e` has the
higher combined score, 23.47 against 22.26, and is the design.

## Frozen design and scored runs · 2026-12-21, 18:16

The Brain arm is `Session.answer` and `DESCRIPTION` in
`src/brain_cli/recall.py`, the same code and text that `brain mcp` serves as
its `recall` tool. The SQLite arm is `recall` and `around` in `history.py`.
The commit that adds this heading controls both runs below. Nothing in
`src/brain_cli/recall.py`, `src/brain_cli/search.py`, `history.py` or
`run.py` changes between them.

Run A, Riley 001–200, both arms, 400 agent runs. Riley's tasks shaped the
design, so this describes the result and proves nothing about new tasks.

    cd bench/dolphin && build/env/bin/python run.py learn-full --tasks 1-200

Run B, Morgan and Alex 001–200, both arms, 800 agent runs, once. It runs
whatever run A shows.

    cd bench/dolphin && build/env/bin/python run.py held --people morgan alex --limit 800

Marks for run B, on the 400 paired tasks. **Brain beats SQLite** if it passes
more tasks, uses fewer tokens per task and fewer seconds per task, and the
95% paired range of the combined-score difference lies above zero. Each
single measure is called a clear lead only if its own 95% range excludes
zero, and otherwise an observed difference. Ranges resample tasks 10,000
times with seed 1221 and keep both runs of a task together
(`python3 bench/dolphin/paired.py --collect learn-full held`).

An agent run that ends without a complete response counts against the budget.
It is started again once under a new run entry, for either arm, and listed.
If it fails twice the task counts as failed. Twenty grades, ten from each
arm, half passes and half failures, are drawn with seed 1221 from run A and
read by hand against the task's criterion.

Results. Run A, 18:18–18:50: Brain 153 of 200, SQLite 131. Run B,
18:50–19:33: **Brain 279 of 400, SQLite 284. Brain did not beat SQLite on
the held-out tasks.** The combined difference is −0.28, 95% range −1.57 to
1.03, and no single measure has a clear leader. Sixteen tasks of run B were
refused before any agent started, because several workers built the two
history files at once. The same command ran them afterwards. No agent run
failed or was repeated, and the count is 800.

## Diagnostic on Riley, after the result · 2026-12-21, 19:33

In 13 of the 34 Riley tasks that only Brain passed, the judge's reason for
failing SQLite names the user. The shared prompt does not say who the user
is, and Brain's first result does. Arm `sqlite-name` is the SQLite arm with
the same line in front of its first result. Compare it with run A's two arms.
If it reaches Brain's passes to within five, the name explains most of the
gain on Riley. This changes no result above, and the design stays as it is.

    cd bench/dolphin && build/env/bin/python run.py learn-name --arms sqlite-name --tasks 1-200

# Round 2: people held out from agent development · 2026-12-21, 21:12

*Corrected on December 22 after a review.* This section first called the 453 tasks blind and their people unseen, and
said both arms had the same limits. Three things limit the first claim. BEAM 500K was learning material, and early scores
on it were seen before the ranking was frozen, so it was never a fresh set. The 180 LongMemEval-S and LoCoMo tasks come from
questions that had been scored for retrieval before, as totals. And the sets were encrypted with a key kept on the same
machine, so the seal shows the order of events and cannot prove that nobody looked. "Held out from agent development" is
what the record supports: no agent run used them before the design was committed. The names `blind` in commands, folders
and receipts are kept, because they name files. What differed between the arms is listed under Round 3.

Agent, judge, system prompt and counting stay as in "One recall call", with six workers instead
of four. The budget is 3,000 new agent starts. Stage names begin with `learn2` or `blind`, and
`build/agent-runs` lists every start.

**Learning people.** Riley and Morgan, whose transcripts may be read, and `people-public-learn`: 55 BEAM
people (100K and 500K files, one question of each of five kinds), the 53 LongMemEval-S calibration
histories and the two LoCoMo calibration conversations with 40 questions each. 408 public tasks. Later
also people written by a model. Alex stays closed.

**Held-out people.** `people-public-blind`, 348 tasks from 143 people: all 35 BEAM 1M histories (168 tasks),
100 LongMemEval-S test histories (one question each) and the eight LoCoMo test conversations (ten
questions each). The questions, answers, rubrics and evidence messages come from the releases. The rule
that picks them is in `people.py`: the first question of a kind for BEAM, the order of a fixed hash for the
others. Nobody chose a task. Licences: BEAM CC BY-SA 4.0, LongMemEval MIT, LoCoMo CC BY-NC 4.0.
BEAM 1M had been downloaded and checked for source IDs, never scored or read. The LongMemEval and LoCoMo
test questions were used before for retrieval scores, as totals only.

Built and sealed at 21:34, before any change to Brain:

    manifest sha256  c81efb724864c2cb8fd6d5431c4a2ea6a050ba0a23a337535efa6868dcc80ba6
    sealed file      c669b8c3f6cd5188001571d3096a92c345a6d5b4c6c6f98507adec1db07ba614

The build printed counts and the hash. `seal.sh` then encrypted the folder and removed the plain copy. It
is opened once, for the scored run, after the design is committed. A second held-out set, written by Gemini
through a script that prints counts only, is added below with its own hash when it is ready.

Before the public set was sealed, the recorded Riley and Morgan runs were read for the causes of failure,
and 80 agent runs on eight BEAM 100K people checked that the converted tasks work.

## Ranking freeze · 2026-12-21, 23:48

`rank` in `src/brain_cli/recall.py` and `hybrid.py` are final for all three retrieval tests. They were
chosen on Riley's and Morgan's recorded queries, BEAM 100K, the 53 LongMemEval-S and the 233 LoCoMo
calibration questions, together. On those sets, against the best earlier profile of each:

| Learning set | Measure | BM25 | Best earlier profile | recall |
| --- | --- | ---: | ---: | ---: |
| BEAM 100K, 355 questions | needed messages in 5 / 25 | 37.10 / 56.23% | 43.88 / 64.70% | 53.28 / 72.63% |
| LoCoMo calibration, 233 | needed turns in 5 / 25 | 51.96 / 71.58% | 76.22 / 83.79% | 76.6 / 89.0% |
| LongMemEval-S calibration, 53 | all sessions in 5 | 92.5% | 94.34% | 96.2% |
| Riley, 200 recorded requests | all messages in 10 / 16 | 65.0 / 68.0% | same | 69.5 / 73.0% |
| Morgan, 200 recorded requests | all messages in 10 / 16 | 59.0 / 66.5% | same | 68.0 / 72.5% |

Not used to choose this ranking: BEAM 500K (629 questions), the 367 LongMemEval-S and the 1,303 LoCoMo
test questions. Each is scored once with this code. What the agent sees around the passages may still change.

    python bench/memory.py bench/dolphin/build/memory --split test --config recall --receipts
    python bench/dolphin/beam.py

Correction to the paragraph above: BEAM 500K was already being scored with this code when it was written,
and the first 35 questions had been seen as a total.

**A second LongMemEval-S attempt · 2026-12-22, 00:25.** The first attempt (revision `3d7d6e8`) ran out of
graphics memory while embedding, because BEAM was using the same card. It ended before any question was
scored, wrote no receipts and showed no result. The ledger in `build/memory` counts it as this configuration's
attempt and refuses another. As `SPLITS.md` provides, the second attempt has its own directory and ledger,
`build/memory-2`. The ranking code is the frozen one: since then only the text of the tool description changed.
The events of both attempts go into `bench/memory-test-runs.jsonl`.

## Written held-out people sealed · 2026-12-22, 00:40

`people.py blind` at commit `729469b`, with only its scheduling changed later. Seven people, 15 tasks each,
105 tasks. The script printed counts per person, then `seal.sh` encrypted the folder. Of 24 tasks written
for each, Sonnet passed 21 to 24 with the evidence messages and failed them without, and a fixed shuffle kept
15. The eighth person, p04, stopped with a `ValueError` in the generator and has no tasks.

    manifest sha256  16620556c4f25b15d3e4d36863e869dd61772b50cc040b183d42ff24183d0a7d
    sealed file      ec4fd7d1858818f05a71b1136a33aa4814b600ed03d8dd1d072ef5d729811c92

Held-out tasks in all: 453, from 150 people. Changes to Brain between 21:34 and this heading were made with this
set unwritten or, by our own account, unread. The public set was sealed before all of them.

## Design freeze and marks for the held-out run · 2026-12-22, 01:10

The Brain arm is `Session.answer`, `rank` and `DESCRIPTION` in `src/brain_cli/recall.py` with `hybrid.py`,
at the commit that adds this heading. The SQLite arm is `sqlite-name` in `history.py`: last round's tool, unchanged, with the
same line that names the user (on 427 tasks no name was known and it said "None", which Brain's tool left out). System prompt, agent, judge and
task tools are the same for both. The memory tools differ in limits and advice: SQLite returns up to 20 whole messages,
and Brain up to 40 passages in 12,000 characters, with advice on contradictions and on the form of an answer. Messages longer than 1,600 characters are stored for Brain as several
passages, as `brain index` does with notes. SQLite keeps and returns whole messages.

Designs tried on the learning people (passes; the same tasks in each row):

| Tasks | sqlite | old recall | 16 passages | 12,000 characters and advice (u) | u in date order (ut) | u, weak matches cut and marked |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| BEAM 100K, 100 | 56 | | 56 | 65 | | |
| of these, kinds 2, 3 and 5, 60 | 25 | | 24 | 32 | | 33 |
| the 64 mixed ones run with ut | | | | 38 | 34 | |
| LoCoMo calibration, 40 | 28 | | 34 | 36 | | |
| LongMemEval-S calibration, 53 | 44 | | 47 | 46 | | |
| Oskar and Nadia, 33 | 20 | | | 26 | | |
| Riley 001–100 | 73 | 76 | | 75 | | 79 |
| Morgan 001–100 | 74 | 71 | | 74 | | 77 |

Also tried and dropped: cross-encoder reranking (helped LoCoMo, hurt Riley, and took 0.2 to 2.3 s a search),
separate slots for standing rules (found no more than simply returning more messages), a closing reminder
to copy every detail (no gain in 168 mixed runs, stopped early), and int8 weights (3 points lower on LoCoMo).

    ./seal.sh open people-public-blind && ./seal.sh open people-blind
    build/env312/bin/python run.py blind --arms brain sqlite-name --people people-public-blind people-blind --limit 920

All 453 tasks, both arms, 906 agent runs, once, in one random order with seed 1221. Marks:

1. **Brain passes clearly more than SQLite** if the 95% range of the paired difference in passes lies above
   zero over all 453 tasks. Ranges resample tasks 10,000 times with seed 1221 as before. Because one person
   has up to 15 tasks, the range that resamples whole people is shown beside it, and the claim needs both.
2. **Tokens and seconds are no worse** if Brain's mean per task is not above SQLite's.
3. Each source (BEAM 1M, LongMemEval-S, LoCoMo, written people) is shown on its own, whatever it says.

A run that ends without a complete response is started once more, for either arm, and listed. If it fails
twice the task counts as failed. No task is dropped. Afterwards Alex, 200 tasks, is run with both arms as a
second look and reported beside this result, not mixed into it.

## Retrieval results with the frozen ranking, and one addition · 2026-12-22, 01:25

LoCoMo test, 1,303 questions: 71.94% of needed turns in five and 86.51% in 25 (before: 68.45 and 79.41).
BEAM 500K, 629: 50.38 and 67.00% (before: 39.26 and 58.41). LongMemEval-S test, 367: all sessions in five
for **344**, 93.73%. The earlier profile had 346 and gbrain has 352, so this mark is **missed**. Of the 23
misses, 13 are among the 96 temporal questions and 9 among the 90 that need several sessions.

The earlier profile was told the date of the question. This ranking reads "2024-05-03" but not "two weeks
ago". `rank` now takes `today` and favors the time that "5 days ago", "last month" or "yesterday" points to,
with the same weights as written dates. `brain mcp` passes the current date. The calibration questions cannot
check it: they stay at 51 of 53. It is added because the total above showed where the misses are, so its
LongMemEval-S test score, run once more in `build/memory-3`, is a **second look** and is reported beside the first.

The held-out agent run does not use it. Its code was copied from commit `2823038` to `build/blind/code` before
this change, and the tool in that run is not told a date.

## Held-out result · 2026-12-22, 01:44 to 02:19

906 runs, none incomplete, none repeated. Brain passed **307** of 453 and SQLite 278. The difference is +29,
95% range +11 to +47 by task and +12 to +48 by person. **Mark 1 is met.** Tokens per task are 16,591 against
39,182. Seconds per task are 9.85 against 9.76, a difference of +0.09 with a range of −0.14 to +0.31. **Mark 2
is met for tokens and narrowly missed for seconds.** Each source is in `paired.py`'s output.

Next, the second look at Alex with the code of the held-out run, both arms:

    build/env312/bin/python run.py second --arms brain sqlite-name --people alex --limit 400

Changed at 02:22, with 15 of these runs started and no result read: 2,622 of the 3,000 agent runs were used,
counting the 233 that wrote and certified people, so all 200 tasks do not fit. The second look is **Alex 001
to 180**, both arms, `--tasks 1-180`. Five runs were cut off when the command was stopped and start again.

## Second look at Alex · 2026-12-22, 02:21 to 02:39

360 scored runs, none incomplete. Brain passed **131** of 180 and SQLite 122. The difference is +9 with a 95% range of
−3 to +21, so this alone would not show a lead. Brain used 1,883 more tokens (+508 to +3,146) and 2.06 more
seconds (+1.66 to +2.47) per task. The machine was busier than in the held-out run. Agent runs used in this
round: 2,987 of 3,000, of which 1,483 were for learning, 233 wrote and certified people, 906 were held out and
365 were Alex, with the five that were cut off. Judge calls are not in that count.

Twenty held-out grades, ten per arm, half passes and half failures, drawn with seed 1221 and read by hand
against their criteria: nineteen agreed. One failure looked too strict (Brain, p01 009). No pass looked wrong.

## Relative dates removed · 2026-12-22, 03:25

The second LongMemEval-S look, with relative dates, has all sessions in five for **342** of 367, against 344
without. Any needed session is in five for 364 against 361. That is no gain on the registered measure, so the
code is gone and `rank` is again the frozen one of 23:48, which every other number uses. **LongMemEval-S
stands at 344**, below the earlier profile's 346 and the 352 that gbrain's published per-question receipt has
on the same 367. The search stops here: calibration has one or two misses left in 53 whatever is changed, so any further
choice would be made on the test questions themselves.

# Round 3: the same tool with a plain ranking · 2026-12-22, registered before its first scored run

Round 2 compared two whole tools. They differed in more than the ranking:

- SQLite returned up to 20 whole messages. Brain returned up to 40 passages in at most 12,000 characters.
- Only Brain's tool asked for the whole request, and only its description told the agent how to treat a changed value,
  a contradiction and a total.
- On 427 of the 453 tasks SQLite's first result began "The user signs as None".

So the 307 against 278 cannot say what the ranking is worth. This round asks that one question.

**Arms.** `brain` is `Session.answer` with `rank` at the commit that adds this heading. `sqlite-matched` is the same
code with `rank` replaced by `plain_rank` in `history.py`: SQLite's own BM25 with its default settings over the distinct
words of the request and the topics. The two share the tool description and its advice, the inputs (`request`, `topics`,
`since`, `until`, `open`), the index file with its passages, the date filter, the 40 passages and 12,000 characters,
the rule that a passage is sent once, and the line that names the user, which appears only where a name is known.

One choice had to be made for the plain arm. Brain leaves out passages under 60% of the best score and marks those
under 80% as background. Those numbers belong to Brain's scores. With them, plain BM25 showed all needed messages for
54.1% of 292 learning tasks, and without them for 66.1% (Brain: 79.1%), counting the first recorded call of each task
and every third task of Riley and Morgan. The plain arm therefore runs without them and fills its 12,000 characters.
That is the stronger opponent. It also costs that arm tokens, so **the token difference is partly this choice.**

**Unchanged from round 2.** Agent Claude Haiku 5.5, judge Claude Sonnet 5.6, the same command line and version
(2.1.326), effort, system prompt, six workers, all 453 tasks, one shuffled order of both arms with seed 1221.

**The judge** sees neither arm's cites. `hide_arm` in `history.py` removes `log:NNN` marks and the tool's own notices
from the text it reads, for both arms. In round 2, 42 of Brain's judgments held such cites and none of SQLite's. The
recorded app calls and the exact checks on them are untouched.

**Nothing is tuned on these tasks,** before or after. The fixes to Brain made before this round are product faults from
a review: redaction, repeats, dates, sizes and loading. On 126 recorded learning calls without `since` or `until`, the
output was the same before and after them, character for character. Two things are known about these tasks already: the
totals of round 2, and the text of one LongMemEval-S result that was printed by accident while the harness was checked.

**Crashes.** A run that ends without a complete answer is kept as `NNN.crash-N` beside its task and started once more,
in either arm. If it crashes again, the task is a failure of that arm. A start that ended before the model said anything
is kept too, but does not use up the repeat. Five failures in a row stop the run until the service answers. A failed
judge call is repeated and changes no agent run.

**Budget.** At most 1,000 agent starts, crashed ones and eight trial runs on learning people included.

**Marks.**

1. *Brain's ranking is better than plain BM25 in this tool* only if the 95% range of the paired difference in passes lies
   above zero both by task and by person. If the ranges hold zero, the result is "no clear difference". If the plain arm
   has as many passes or more, the first line of the results says so.
2. The +29 of round 2 is split into ranking (`brain` − `sqlite-matched`, a paired result) and tool (`sqlite-matched` −
   the 278 of round 2). The second part compares runs from different hours and with a judge that saw cites, so it is
   an estimate.
3. Passes, exclusive wins, tokens, seconds and searches are shown per source and in total, whatever they say, and also
   how often each arm was shown every needed message.

    build/env312/bin/python run.py rematch --arms brain sqlite-matched --people people-public-blind people-blind --limit 1000
    python3 bench/dolphin/paired.py --collect rematch

## Round 3 result · 2026-12-22, 05:18 to 05:50

906 runs, none crashed, none repeated, 914 agent starts with the trial runs. Brain passed **309** of 453 and the matched SQLite
arm **296**. The difference is +13, 95% range −3 to +30 by task and −3 to +29 by person. **Mark 1 is not met: no clear
difference.** Of the lead over round 2's SQLite tool, about 18 tasks came with the better tool and 13 with the ranking.
No text the judge read held a cite of either arm. The line that names the user appeared in the same 11 tasks in both.
