# The same tool with two rankings · December 22, 2026

**With the same tool around it, Brain's ranking shows no clear lead over plain SQLite search in passed tasks: 309
against 296 of 453, a difference of +13 with a 95% range of −3 to +30.** The range by person is −3 to +29. Both ranges
hold zero, so by the mark in the [protocol](PROTOCOL.md) this is a tie. Brain used a quarter fewer tokens.

The arm `sqlite-matched` is Brain's `recall` with one function replaced: SQLite's own BM25 ranks the passages. The
description and its advice, the inputs, the passages, the date filter, the limit of 12,000 characters, the rule that a
passage is sent once and the line that names the user are the same code. The judge saw no cites from either arm.

**What still differed.** SQLite kept its weak matches, while Brain left out every passage under 60% of its best score
and marked those under 80% as background. Brain's server also loaded its model beforehand, when it started, so its seconds
do not show the full cost of loading it. The token saving is therefore not all ranking, and this run cannot say how much of it is.

| Tasks | Passed, Brain / matched SQLite | Only Brain / only SQLite | Difference, 95% by task | by person | Every needed message shown | Round 2 SQLite, passed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| **All, 453** | **309 / 296** | 41 / 28 | **+13 (−3 to +30)** | −3 to +29 | 350 / 297 | 278 |
| BEAM 1M, 168 | 85 / 75 | 20 / 10 | +10 (−1 to +21) | 0 to +21 | 101 / 55 | 73 |
| LongMemEval-S test, 100 | 91 / 88 | 6 / 3 | +3 (−3 to +9) | −3 to +9 | 95 / 85 | 88 |
| LoCoMo test, 80 | 55 / 51 | 8 / 4 | +4 (−3 to +11) | −1 to +10 | 64 / 61 | 48 |
| Written people, 105 | 78 / 82 | 7 / 11 | −4 (−13 to +4) | −12 to +4 | 90 / 96 | 69 |

| Tasks | Tokens per task, Brain / matched / round 2 SQLite | Difference to matched | Seconds | Difference to matched | Searches |
| --- | ---: | ---: | ---: | ---: | ---: |
| **All, 453** | 17,747 / 23,690 / 39,182 | −5,943 (−6,811 to −5,103) | 9.02 / 9.13 / 9.76 | −0.11 (−0.31 to +0.10) | 1.19 / 1.32 / 1.62 |
| BEAM 1M | 21,667 / 27,957 / 73,921 | −6,291 (−8,254 to −4,405) | 9.98 / 9.78 / 11.26 | +0.20 (−0.18 to +0.57) | 1.22 / 1.53 / 2.12 |
| LongMemEval-S test | 14,126 / 19,964 / 23,762 | −5,838 (−7,050 to −4,723) | 7.38 / 7.57 / 8.17 | −0.18 (−0.49 to +0.12) | 1.08 / 1.15 / 1.21 |
| LoCoMo test | 13,882 / 19,694 / 13,163 | −5,812 (−7,297 to −4,412) | 7.38 / 7.81 / 8.16 | −0.43 (−0.85 to −0.04) | 1.15 / 1.35 / 1.31 |
| Written people | 17,869 / 23,457 / 18,111 | −5,588 (−6,790 to −4,411) | 10.31 / 10.58 / 10.10 | −0.27 (−0.74 to +0.20) | 1.26 / 1.13 / 1.45 |

**What the lead of round 2 was made of.** The better written tool took SQLite from 278 to 296, and Brain's ranking adds 13
more, a share that chance could explain. So the tool gave about 18 tasks and the ranking about 13. The 18 compare
runs from different hours, and in round 2 the judge still saw cites, so it is an estimate.

**What the ranking does do.** It showed the agent every needed message in 350 tasks against 297. On the written people it
was the other way round, 90 against 96, and SQLite passed 4 more there. Better evidence turned into few extra passes.
The token saving is partly a choice made before the run: the plain arm always fills its 12,000 characters, weak
matches included, because on learning people that showed it more evidence.

**Memory.** Comparing a question with the vectors peaked at about 37 MB, measured with 600 passages of 512 tokens. That is
the matching step alone, without the model, its libraries and Python. The current code splits the work into smaller parts and
peaks at about 20 MB in the same test. A whole `brain find --hybrid` over 30,000 passages takes 275 MB.

The run: 906 agent runs, none crashed, none repeated, plus eight trial runs on learning people, 914 of at most 1,000.

# Round 2: whole tools compared · December 22, 2026

**On 453 tasks held out from agent development, from 150 people, Brain passed 307 and the first SQLite search tool 278.**
This compares two whole tools and not two rankings; see above for the ranking alone. The difference is
+29, with a 95% range of +11 to +47 when tasks are resampled and +12 to +48 when whole people are. Brain used
16,591 tokens a task and SQLite 39,182. Both took just under ten seconds. The agent is Claude Haiku 5.5 and
the judge Claude Sonnet 5.6. Both arms had the same agent, judge and system text. The [protocol](PROTOCOL.md)
registered the design, the tasks and the marks first.

The tools differed in more than the ranking. SQLite returned up to 20 whole messages, Brain up to 40 passages in 12,000
characters. Only Brain's tool asked for the whole request and gave advice on contradictions and on the form of an answer.
On 427 tasks SQLite's first result said "The user signs as None", where Brain's said nothing.

| Tasks | People | Passed, Brain / SQLite | Difference, 95% range | Tokens, Brain / SQLite | Seconds, Brain / SQLite |
| --- | ---: | ---: | ---: | ---: | ---: |
| **All held out, 453** | 150 | **307 / 278** | **+29 (+11 to +47)** | 16,591 / 39,182 | 9.85 / 9.76 |
| BEAM 1M, 168 | 35 | 84 / 73 | +11 (0 to +23) | 20,447 / 73,921 | 10.97 / 11.26 |
| LongMemEval-S test, 100 | 100 | 90 / 88 | +2 (−4 to +8) | 12,906 / 23,762 | 8.08 / 8.17 |
| LoCoMo test, 80 | 8 | 53 / 48 | +5 (−2 to +13) | 12,550 / 13,163 | 8.04 / 8.16 |
| Written people, 105 | 7 | 80 / 69 | +11 (+2 to +21) | 17,009 / 18,111 | 11.10 / 10.10 |
| Second look, Alex 001–180 | 1 | 131 / 122 | +9 (−3 to +21) | 20,787 / 18,903 | 13.84 / 11.78 |
| Learning, Riley 001–100 | 1 | 79 / 73 | +6 (−3 to +15) | 21,160 / 22,742 | not matched |
| Learning, Morgan 001–100 | 1 | 77 / 74 | +3 (−4 to +11) | 22,216 / 23,012 | not matched |

Difference in tokens over all held-out tasks: −22,592 (−26,860 to −18,722). In seconds: +0.09 (−0.14 to
+0.31). The registered mark for passes is met, by task and by person, and so is the one for tokens. The mark for seconds
said Brain's mean must not be higher, and it is, by 0.09. On the written people Brain was a full second
slower (+0.63 to +1.40) and on Alex two. Loading the model on a busy machine is the likely cause.
On Alex Brain also used more tokens (+508 to +3,146), and its lead there is not clear.

The lead does not rest on one source. Without BEAM it is +18 (+5 to +32), without the written people +18 (+3
to +33), and without the 34 BEAM questions that reward pointing out a contradiction, which Brain's advice asks for, +21 (+4 to +38).

## What changed

Brain now shows the agent more of what it needs. All evidence messages were seen in 351 of the 453 tasks,
against 278 with SQLite.

1. **One ranking of words and meaning.** Every word of the request is matched to the nearest token of every
   passage by a small local model (mxbai-edge-colbert, 32 million parameters). That is 80% of a score and BM25
   is 20%. Neither reranker nor cloud.
2. **Who said it.** In a chat log, what the user said, or a person the request names, ranks above what an
   assistant answered.
3. **What is beside it.** A short message leans on its neighbors, and a reply gains from the question before it.
4. **When.** Days, months and years in the request, as before.
5. **Enough, and no more.** Up to 12,000 characters. Passages far below the best are left out, and weaker
   ones are marked as background. With that, Riley and Morgan went from 149 to 156 of 200, a small step that
   chance could explain, for 2,350 fewer tokens a task.
6. **Which is newer.** The tool says that a higher line is later, that the latest value is the answer, and when
   to point out a contradiction. With this advice and the size from point 5, BEAM 100K went from 56 to 65 of 100
   on the same ranking (+2 to +16).

Points 1 to 3 come from how conversations work and were chosen on 1,041 recorded questions from 77 learning
histories at once. A trick that suited one voice lost there: listing results in date order, reranking with a cross-encoder and
separate slots for standing rules were all dropped. The [protocol](PROTOCOL.md) has the score of each design.

## Retrieval before and after

| Benchmark | Questions | Measure | BM25 | Before | Now | Others |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| BEAM 100K + 500K | 984 | needed messages in 5 | 34.32% | 40.93% | **51.43%** | |
| | | needed messages in 25 | 52.22% | 60.68% | **69.03%** | |
| LoCoMo test | 1,303 | needed turns in 5 | 46.47% | 68.45% | **71.94%** | |
| | | needed turns in 25 | 64.20% | 79.41% | **86.51%** | |
| LongMemEval-S test | 367 | all needed sessions in 5 | 83.11% | **94.28%** (346) | 93.73% (344) | gbrain 352 |

"Before" is the best of a separate profile for each benchmark. "Now" is one ranking for all. BEAM 500K alone
went from 39.26 to 50.38%. The ranking was not chosen on it, but early scores on it had been seen. LongMemEval-S is a **loss**: two
questions below our earlier profile and eight below gbrain. Its first attempt crashed before scoring. A
second look with relative dates ("two weeks ago") scored 342 and that code was removed.

Against numbers that others publish:

- **gbrain, LongMemEval-S.** Same rule: every needed session among the first five. Its page reports 451 of 470
  answerable questions (95.96%). We score the 367 held-out ones. Its published per-question receipt has 352 of
  those. It uses hosted embeddings and a hosted reranker.
- **SuperLazy, LoCoMo.** Same rule: the share of needed turns among the first five. It reports 79.3% on 1,536
  questions. Our 1,303 test questions and 233 calibration questions are 1,536 together, and on them we have 72.6%.
- **Ogham, BEAM 100K at 10.** A different rule. One hit is a user message with its reply, all 400 questions count, and
  the 40 with no answer count as found. It reports 0.737. Counted that way we have 0.690. BEAM 100K is a learning
  set here. By single messages, on the 355 questions with evidence, we have 61.9%.

## How the held-out tasks were made

[people.py](people.py) builds both sets and [seal.sh](seal.sh) encrypts them with a key kept on the same machine. 348 tasks turn public questions into a
document to write: all 35 BEAM 1M histories, 100 LongMemEval-S test histories and the eight LoCoMo test
conversations. A fixed rule or the order of a hash picks each question, and the releases supply answers, rubrics and
evidence. 105 more come from seven invented people. Gemini planned dated facts and the tasks that need them,
Claude Haiku worked the facts into 750 messages per person, and a task stayed only if Claude Sonnet could do it
with the evidence messages and not without. Of eight planned people one failed in the generator.

The public set was sealed at 21:34 on December 21, before any change to Brain. The written set was sealed at
00:40, and changes to Brain before that were made while it was unwritten or, by our own account, unread. Both hashes were committed then. The design was
committed at 01:10, the seals were opened after that by the indexing script, and the run took its code from that commit.
Rebuilding the public set gives the same hash.

Limits of this. The seal shows the order of events, and since the key was at hand it cannot prove that nobody looked. The converted tasks ask a question and want a short document, which is easier to grade than
DolphinBench's work tasks. The written people's messages come from the same model family as the agent. The 180
LongMemEval-S and LoCoMo tasks come from questions that had been scored for retrieval before, as totals. Most of the token gap comes from
long assistant answers in BEAM and LongMemEval-S: SQLite returns whole messages, as it did last round, and Brain returns
passages of at most 1,600 characters. BEAM's labels are noisy. Of 20 knowledge-update tasks read in learning, later messages had
replaced three of the expected answers, and two were missing from the listed evidence.

## Repeat it

    python bench/dolphin/paired.py                    # the table, from the committed receipts
    bash scripts/reproduce-memory.sh bench/dolphin/build/memory   # fetches and scores LongMemEval-S and LoCoMo
    bash bench/dolphin/beam.sh                        # BEAM retrieval
    bash bench/dolphin/beam.sh people.py public-blind # the 348 public tasks, same hash
    bash bench/dolphin/run.sh rematch --arms brain sqlite-matched --people people-public-blind --limit 700
    bash bench/dolphin/run.sh blind --arms brain sqlite-name --people people-public-blind --limit 700

The data comes from [four public sets](../../DATA-NOTICE.md).
The written people stay in the ignored `build/people-blind.sealed`. `people.py blind` writes new ones. The
indexes were built on a graphics card with the same weights. An index built on a processor scores a little lower on the LoCoMo calibration questions: 76.0 and 88.1% at five
and 25, against 76.6 and 89.0%. Agent runs in round 2: 2,987, and the judge's calls on top.

# One recall call, the round before · December 21, 2026

**On 400 held-out tasks Brain and SQLite tied. Brain passed 279 and SQLite
284.** Brain led clearly on Riley, the person whose tasks shaped the design,
and that lead did not carry over. These runs use Claude Haiku 5.5 with a
Claude Sonnet 5.6 judge. They cannot be compared with the Codex runs below.
The [protocol](PROTOCOL.md) registered the design, commands and marks first.

| Tasks | Arm | Passed | Tokens per task | Seconds per task | Combined |
| --- | --- | ---: | ---: | ---: | ---: |
| Riley 200, used for design | Brain | 153 (76.5%) | 18,531 | 12.43 | 23.41 |
| | SQLite | 131 (65.5%) | 23,710 | 13.41 | 17.16 |
| | Difference, 95% range | +22 (+9 to +35) | −5,179 (−6,363 to −4,058) | −0.98 (−1.42 to −0.56) | +6.26 (+4.23 to +8.34) |
| Morgan and Alex 400, held out | Brain | 279 (69.8%) | 22,212 | 10.03 | 19.62 |
| | SQLite | 284 (71.0%) | 22,387 | 9.87 | 19.90 |
| | Difference, 95% range | −5 (−21 to +11) | −175 (−1,388 to +1,074) | +0.15 (−0.05 to +0.36) | −0.28 (−1.57 to +1.03) |
| Morgan 200 | Brain / SQLite | 147 / 155 | 26,286 / 25,456 | 10.01 / 9.73 | 18.55 / 20.03 |
| Alex 200 | Brain / SQLite | 132 / 129 | 18,139 / 19,319 | 10.04 / 10.01 | 20.96 / 19.75 |

On the held-out tasks 32 passed only with Brain and 37 only with SQLite.

## Why Brain lost before

The earlier SQLite arm had no SQL tool. Both arms had the same two tools and
returned the same number of messages, so the gap came from ranking. The
released facts name the message each task needs. On Riley's 200 recorded
Codex tasks, Brain's first search held all of them for 53 tasks and SQLite's
for 115. After every search it was 109 and 156. Of Brain's 50 failures, 38
never saw a needed message. The other 12 saw everything and left a detail
out or got it wrong. For SQLite's 27 failures it was 17 and 10. Brain scored
each topic alone and took turns between them, which favors messages that
match one topic. SQLite scored all words together.

## What changed

`recall` scores the whole request and its topics in one BM25 query, limits
the weight of repeated words, favors messages from dates the request names,
sends each message once and opens by naming the user. Replaying recorded
queries from both arms on Riley, ten results held every needed message for 137 tasks,
against 115 with SQLite's ranking. Embeddings and the MiniLM reranker added
nothing on those queries and were left out. Raw SQL as the agent's tool did
worst: 33 of 50 passed against 39 for the SQLite search tool, at 87,750
tokens per task.

## Why Riley's gain did not carry over

Part of it was the line that names the user. The shared prompt does not say
who the user is, and some checks need the name. SQLite with the same line
passed 140 of Riley's tasks, which is 9 of the 22 extra passes. That is short
of the registered mark for explaining most of the gain. Brain kept a lead of
13 (95% range +1 to +25) on tasks its design was built on. With Haiku there was also
less left to win: SQLite's first search already held all evidence for 62% of
Riley's tasks and Brain's for 67%.
Morgan's and Alex's transcripts were not opened, so the cause there is
unchecked.

The new ranking is not better everywhere. On 984 BEAM questions it found
31.97% of referenced messages in the first five, below plain BM25 at 34.32%
and Brain's existing BEAM profile at 40.93%. On the calibration questions it
scored 56.82% against 51.96% on LoCoMo turn recall at five, and found
complete evidence in five for 48 of 53 LongMemEval-S questions against 49.
The profiles behind the published retrieval results do not use it.

Those profiles were rerun in full. Every one of the 367 LongMemEval-S and
1,303 LoCoMo questions scored the same as before (94.28% complete at five,
68.45% turn recall at five). All 984 BEAM questions gave the same BM25
result. BEAM's neural profile and the 16-client speed test were not rerun.

## Judge check

Twenty Riley grades, ten per arm, half passes and half failures, were read
against their criteria with the arm visible. Eighteen agreed. The two
disagreements were failures that looked too strict, Brain 134 and SQLite 19.
No pass looked wrong.

## Tool descriptions

Brain: `DESCRIPTION` in [recall.py](../../src/brain_cli/recall.py).

> Search the user's dated messages and notes. One call normally finds everything a task needs.
> request: the user's request, copied word for word. topics: 2-4 short groups of rare terms (names, labels,
> specific nouns) you expect in the text. since/until: ISO days, only to restrict the search to a period.
> Results are complete passages, best first. A follow-up returns only passages you have not seen.
> open: cites (file:line) to read together with their neighbors.

SQLite: two tools in [history.py](history.py).

> recall: Search dated user messages with SQLite full-text search. Start with one batch of
> 2-4 short groups of rare terms (names, labels, specific nouns) covering each aspect,
> including standing preferences. 10 results is typical, 20 at most. Messages are
> complete. Try a focused follow-up for gaps.
>
> around: Read a message ID and nearby messages in original order. Radius 0-5. Only for missing context.

Agent runs: 1,163 for learning and 800 held out. Recompute the table from
[the receipts](paired.jsonl) with `python3 bench/dolphin/paired.py`.

# Brain on DolphinBench · December 21, 2026

**SQLite led the local comparison with 9.85 effective passes per 100.
Brain scored 7.35.** SQLite also passed 46 more tasks, used 10.40 million
fewer tokens and finished faster. Brain missed the 85.7% target. The
estimated price of its reported usage came in below $4.73.

The strongest result for Brain was on a separate
[LongMemEval-S retrieval test](../../MEMORY-RESULTS.md#effective-complete-retrievals-per-100).
It scored 36.85 effective complete retrievals per 100, ahead of whole-session
SQLite at 35.94 and gbrain keyword search at 31.04. The narrow lead over
SQLite has a paired 95% interval that includes zero. Neither that ordering
nor the [Quora throughput result](README.md#exact-bm25-on-beir-quora)
establishes a general lead in agent memory.

## Matched actions, graded locally

Effective passes per 100 = 100 × passes / (tasks + summed agent seconds / 30
+ agent and ingestion tokens / 10,000). Each additional 30 seconds or
10,000 tokens counts as one extra task in the denominator. The
[protocol](PROTOCOL.md) predates the first pilot score. It was committed at
11:01 on December 21, and the design froze at 11:14 after 37/40 on Riley.
Morgan and Alex were held out. All final Riley turns were fresh.

The pinned [September 23 release](https://github.com/mem0ai/dolphinbench/tree/81cb6f8405b40a9e76089cef650806a80af06ea2)
provided the data, apps, checks and judge prompts. Each final arm used
GPT-5.6 Luna at high effort and GPT-5.6 Sol at medium, with at most six concurrent invocations. All
13,539 messages stayed raw. Ingestion cost zero model tokens. Dollar
amounts are standard API price equivalents for reported agent usage.
There was no paid API spend. Grading is excluded.

| Split | Arm | Effective | Passed | Rate | Summed s | Total tokens | Tokens/task | USD | Median task s | Search p50 / p95 ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| All 600 | SQLite | 9.85 | 504 | 84.00% | 27,026 | 36,156,167 | 60,260 | 2.9895 | 35.75 | 8.47 / 26.46 |
| All 600 | Brain | 7.35 | 458 | 76.33% | 29,298 | 46,551,339 | 77,586 | 3.5379 | 40.39 | 10.23 / 35.15 |
| All 600 | Apps alone | 0.28 | 12 | 2.00% | 23,706 | 29,070,641 | 48,451 | 2.5245 | 34.18 | — |
| Held 400 | SQLite | 9.43 | 331 | 82.75% | 19,798 | 24,510,132 | 61,275 | 1.9729 | 43.40 | 5.22 / 23.35 |
| Held 400 | Brain | 7.43 | 308 | 77.00% | 21,625 | 30,225,014 | 75,563 | 2.2738 | 47.50 | 6.10 / 33.33 |
| Held 400 | gbrain | 6.09 | 322 | 80.50% | 14,253 | 44,079,817 | 110,200 | 2.8926 | 28.26 | 185.15 / 345.95 |
| Held 400 | Apps alone | 0.27 | 8 | 2.00% | 15,124 | 20,216,712 | 50,542 | 1.6534 | 31.98 | — |

| Arm | Riley effective, passes / 200 | Morgan effective, passes / 200 | Alex effective, passes / 200 |
| --- | ---: | ---: | ---: |
| SQLite | 10.78, 173 | 9.41, 177 | 9.45, 154 |
| Brain | 7.18, 150 | 7.31, 166 | 7.58, 142 |
| gbrain | — | 4.79, 172 | 8.86, 150 |
| Apps alone | 0.29, 4 | 0.53, 7 | 0.06, 1 |

Brain and SQLite both passed 427 tasks. SQLite alone passed 77, Brain
alone passed 31 and both missed 65. Brain made 1,400 timed searches versus
1,153 for SQLite. Brain's searches consumed 18.79 seconds in total, a
small part of 29,298 agent seconds. Even instant search would leave the
pass and token gaps. A useful next test on new development data is whether
a shorter first response reduces repeated retrieval while preserving
corrections. These measurements cannot isolate the cause of the failures.

Brain and SQLite were interleaved. gbrain and the held-out app-only
control ran later that day. Host load, provider capacity and automatic
reconnects varied. Other local retrieval jobs shared the machine.
Search time includes gbrain's local socket. Its adapter uses keyword
search over full records. The remaining 195 invocations could not cover
even the 200 Riley agent turns for gbrain. No gbrain 600-task score exists
in this experiment.

Two incomplete turns timed out before any app action. Brain Morgan 020
and SQLite Alex 021 each include the original 360 seconds plus the
successful replacement turn. SQLite's two earlier lookups also count.
Neither interrupted turn reported token usage. The affected cost and
token totals cover observed usage. Their effective scores are upper bounds.
Turn totals also cannot distinguish individual requests above the long
context threshold. Local batching of judge cases, raw ingestion and
Codex accounting limit comparability.

## Published runs on other harnesses

Each row covers 600 tasks. Checked December 21, 2026. Dates are for the
source or, when marked, the date checked. The passes-per-dollar column
was added after the pilot. Vendors include different services in cost.
The [published CSV](published.csv) retains full precision and source links.

| System and source | Effective | Passes per USD | Passed | Rate | Agent s | Tokens | USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [Hatchery raw log, Dec 2](https://hatchery.build/blog/the-bitter-lesson-for-agent-memory) | 6.72 | 108.65 | 514 | 85.7% | 19,762 | 63,871,966 | 4.73 |
| [Graphon V1, Nov 4](https://github.com/mem0ai/dolphinbench/pull/12) | 29.16* | 42.58 | 504 | 84.0% | 19,182 | 4,892,828* | 11.84 |
| [Supermemory own, checked Dec 21](https://supermemory.ai/research/dolphinbench/) | — | 7.00 | 498 | 83.0% | — | — | 71.18 |
| [Bilinc, updated Dec 21](https://bilinc.space/benchmark) | — | 7.97 | 443 | 73.8% | — | — | 55.61 |
| [Mem0, Sep 23](https://github.com/mem0ai/dolphinbench/tree/81cb6f8405b40a9e76089cef650806a80af06ea2/results) | — | 4.41 | 424 | 70.7% | — | — | 96.21 |
| Hindsight, same Sep 23 release | — | 4.93 | 417 | 69.5% | — | — | 84.65 |
| Honcho, same Sep 23 release | — | 2.88 | 411 | 68.5% | — | — | 142.85 |
| Built-in, same Sep 23 release | — | 6.41 | 394 | 65.7% | — | — | 61.48 |
| Supermemory Hermes, same Sep 23 release | — | 1.03 | 355 | 59.2% | — | — | 345.64 |

\* Graphon's number uses reported agent and ingestion tokens only. Its
separate answer model is included in dollars, with token volume unchecked.
Dashes denote unchecked inputs or scores. None of these systems was run
locally. Hatchery's raw event importer and SQL tools differ from our SQLite
control. The 7.35 versus 6.72 comparison crosses harnesses and Brain
passed 56 fewer tasks.

## Audit

Run `python3 bench/dolphin/report.py` to recompute local action results
from [2,240 numeric records](tasks.jsonl). Filter [chart.csv](chart.csv)
to stage `final` and split `held` or `all`. Run
`python3 bench/dolphin/retrieval_report.py` for the 367 matched retrievals.
The [instructions](README.md) cover a clean rerun, source archives,
pricing, the official ingestion requirement and the cost still unchecked
for an official submission.
