# Is Brain first now? · protocol, December 22, 2026

Written and saved after Brain's code was frozen and before the first scored run. Commit ids are marks in time from the development and cannot be checked out here. The text down to "Added on December 23" is as registered, also where the test then went another way: the control differs in more than the ranking, 17 histories had no vectors, and 47 tasks were timed instead of 48 ([results](RESULTS-FIRST.md)). Practice used other histories and other tasks, listed below.

## Question and measure

The measure is the one of the [last test](../number1/PROTOCOL-NUMBER1.md), unchanged: **effective passes per 100** =
100 × passes / (tasks + total agent seconds / 30 + total agent tokens / 10,000). Tokens are input (cache reads and writes counted once) plus output
with thinking.

**"Number one"** as in the last test: the highest score, a 95% range of the difference that stays above zero against every tool that ran, by task and **by whole
history**, and passes not worse than the best rival by more than 3 in 100. The range by history decides.

**Second result: right answers alone.** Passes of each tool, and Brain minus each rival in passes per 100, with ranges by task and by history.
"More right answers than X" may be said only if the range by history stays above zero. "As many as X" needs its lower end above −3.

Shown besides: the score with loading charged, every source by itself, weights halved and doubled, Memora's other pass marks.

## Why this many

From the receipts of the last test ([power.py](power.py)): the gap to Mem0 as it was (0.4 to 3 points) cannot be settled at any size that fits here. If the changed Brain
needs 35% fewer tokens, 44 histories settle it in 64 of 100 simulated tests, and in 97 of 100 if it also turns a tenth of its misses into passes (22 histories: 26 and 70).
Practice says about 40% fewer tokens and an eighth of the misses. 44 were planned; the machine allows 27 (see Mem0 below). For right answers alone 47 histories are too few (practice: 3.8 passes per 100 more than plain files, 17% of tasks
decided differently: 780 tasks would settle a gap of 4 in about three tests of four). So a second part was added for the tools that load without a language model.

| Part | Histories | Tasks | Tools |
| --- | ---: | ---: | --- |
| A | 47 | 780 | `brain`, `sqlite`, `files` |
| A, where Mem0 is loaded | 27 | 404 | also `mem0` |
| a third of A, drawn at random | 47 | 260 | also `hatchery`, `none`, `told` |
| B | 35 new, and 120 more questions about the three companies of A | 576 | `brain`, `sqlite`, `files` |

B runs history by history in a drawn order. What is not complete by 01:45 is left out as whole histories.

Against a tool that ran on fewer tasks, both are compared on those tasks.

## Tasks

Drawn by [draw.py](draw.py) (seed 1223) with the code of the last test. **No history of the 413 and 74 tasks of the last test is used,** and none was used in practice.

| Source | A | B |
| --- | --- | --- |
| Memora | 4 people, a month and a week each (written apart from each other): 120 | the same 4 people, three months each: 120 |
| EverMemBench | 3 companies: 240 | the same 3, other questions: 120 |
| PersonaMem-v2 | 30 people: 240 | 27 people: 216 |
| Public work notes | Rust language team 2021, its design meetings, Rust compiler team 2021, IPFS 2018, Optech 2021 and 2024: 180 | Rust compiler team 2023, IPFS 2019, Optech 2019 and 2023: 120 |

Work-note questions were written and checked as in the last test (`../number1/noteqs.py`), before any tool ran on them. Notes without a day in their file name are left out, so that no
date is made up (the fault of eight tasks last time). Memora asks many people the same question in the same words ("What tasks remain on my todo list this month?"); the
wording of about a sixth of the tasks therefore also occurred in practice or in the last test, about other people. While building the lists I read eight
work-note questions to check that they are sound.

**Practice** used: a week each of six other Memora people, three months each of two of them, one EverMemBench company, eight PersonaMem people, two folders of minutes (Node.js
security group and steering committee), 340 tasks in all. Two of the six (business executive, content writer) were not used in the last test, so their month was taken out of this one.

## Tools

| Arm | What it is |
| --- | --- |
| `brain` | this branch, commit 118bcfe, installed from that commit with its `mcp` and `hybrid` extras, default settings and its `read_only` setting, because the histories are frozen. So it serves one tool, `recall`. |
| `sqlite` | the matched control: the same server, tool, texts, complete lists, sums, limits and index. Only the ranking of `request` is SQLite's BM25 instead of Brain's (`../number1/arms/sqlite.py`). Whatever `brain` gains over it is the ranking; whatever both gain is the new interface. |
| `files` | Claude Code's Glob, Grep and Read in a linked Obsidian vault, as in the last test |
| `mem0` | mem0ai 2.2.1 as in the last test. Loading takes about 35 processor seconds and a model call for every 20,000 characters, one after the other in each history. Loaded are the eight Memora histories, the six note folders and the first 13 people drawn; not the three companies (250 calls each) and the other 17 people. This was decided by the clock, before any scored run. |
| `hatchery` | as in the last test, where it was far behind on this measure and level on right answers |
| `none` | no memory, the floor |
| `told` | `files` with the six sentences on how to answer that Brain's tool text holds, word for word (newest counts, leave out what was replaced, days, weeks): how much of a gap to plain files is advice and not memory |

gbrain, Hindsight and Cognee do not run again. In the last test gbrain and Hindsight were clearly behind Brain as it was. Cognee was not clearly behind (3.56, −0.27 to +7.27
by task); so nothing new is said about Cognee.

## Runs

- Agent Claude Haiku 5.5, Claude Code 2.1.326, medium effort, the same system text, 600 seconds: `../number1/run.py`, to which only the job lists, the quiet pass and the arm `told` were added.
- At most 8 model calls at once over the whole job (runs, judge and Mem0's loading together), at most 6 processors and 12 GB. Within A all arms and tasks run in one shuffled order, B follows,
  Mem0's runs come when its histories are loaded. **No seconds are taken from these runs**, because other jobs share the machine and its load changes.
- **Seconds** come from one quiet pass after them: 48 tasks of A drawn by source, all tools on one task before the next task, in a drawn order, two at a time. A run starts only while the 1-minute load is at most 12, and is
  thrown away and repeated if the load is above 12 at its end. The mean of a tool's quiet runs on a source stands for its seconds on every task of that source; in the ranges the quiet runs are drawn again too.
  If there is no such quiet hour by 02:30, the measure cannot be filled in as registered. Then passes and tokens are reported, and how many seconds a task it would take to turn the order.
- A run without a complete answer is started once more, for any arm; if it fails twice the task counts as failed, with its seconds.
- Mem0's cut-off is 00:15. A history that is not complete then is left out of that comparison, for both.
- Vectors for Brain were computed on the graphics card with the same model file and storage (largest difference of any stored number from the processor's: 1 of 127). The score with
  loading uses the processor's time, measured in the quiet pass on three of the histories.
- Grading: `../number1/grade.py`, unchanged: letters without a judge, Claude Sonnet 5.6 for the rest, tool names and paths removed. I read at least 50 grades.
- Ranges: 10,000 resamples, seed 1222, the same for all arms. As a check also with the person or repository as the unit (Memora's week, month and quarter of one person together, folders of one
  repository together).
- Nothing in Brain, the prompts, the tasks or the judge changes after the first scored run. It is run once.
- Tasks: `tasks.jsonl` sha256 `765fdaa9340ec827d0afa9de1070bb9e629a3d5b913aaa474087ea073e4c1ba0`, job lists from [plan.py](plan.py).
- Practice was done at a load of 35 to 79. Its seconds, and the seconds of the simulated tests above, are used for nothing else.

## Added on December 23, 2026: a check after the fixes

A review after the test found faults in `recall`'s totals, long lists and `open`. Fixing them changed the program, so it is no longer the one that was measured. Written before any run of this check:

- 61 of the 340 practice tasks (60 by the share of each source, rounded), drawn with seed 1226 by [check.py](check.py). None of the 1,356 tasks. Practice tasks are not new to Brain: the version before the fixes was chosen on them, which favors it.
- Brain before (the measured version) and after the fixes, one run each, the same agent, prompts and notes as in the test, in one shuffled order, graded with the corrected grader.
- Reported are right answers, tokens and calls, and every task that only one version got right. No seconds, because other work shares the machine.
- 61 tasks can only show a large harm. A difference of a few tasks either way is noise; it will be called neither a gain nor proof of no loss. The tasks only the old version got right are read one by one, to see whether a fix caused it.

### A second check, written after the first one was read and before any run of it

The first check showed harm: 40 right answers instead of 43, and 18,978 tokens a task instead of 14,453. Read one by one, the cause of most of the extra tokens was the new tool text. It said that `every` stands "without request, topics or open", and the agent then combined them on 22 of 61 tasks instead of 4. Each time it was refused and asked again. The tool text is now the measured one with one short sentence about `after`; the refusal stays. Nothing else in Brain changed.

- 61 other practice tasks, drawn the same way with seed 1227: Brain before and the version here, one run each. This is the check that counts.
- The version here also runs once more on the first 61 tasks and is set beside the runs of the version before from the first check. The fix was made on these, so that favors it.
- Both checks are reported, whatever they show.

### A third and last check, written after the second one was read and before any run of it

The second check: 41 right answers instead of 46, 18,652 tokens a task instead of 15,295. On the first 61 tasks: 43 and 43, 16,523 instead of 14,453. The agent still combined `every` with a request on 20 of the 122 tasks (the version before: 8), and refusing the call cost it another turn or more. These 20 tasks hold half of the extra tokens; four more hold a third of them, because the agent now reads long lists to their end. The other 98 took 4% more, with 70 right answers instead of 72. So `every` with a request is no longer refused: the list is made, and its first line says that the request was not searched. `every` with `open` stays refused.

- 61 more practice tasks, none of them in the first two checks, drawn the same way with seed 1228: Brain before and the version here, one run each.
- There is no fourth. Whatever this one shows is reported beside the other two, and Brain's `recall` does not change after it.

### A fourth check, after a second review, written before any run of it

The third check was meant to be the last. Then a second review of the version it had measured found that totals were still wrong in some lists, that replies which corrected a message were still left out, and that a list could name a place to go on from that the tool does not accept. So `recall` changed again. A total is given only when every row is one plain amount of the same kind; in the chats of the practice tasks that is rare, so the agent has to add up by itself. And every reply is listed unless it is word for word the message before it, so lists are longer. Both can cost right answers and tokens.

- 61 more practice tasks, none of them in the first three checks, drawn the same way with seed 1229: the version of the third check ("before") and the one with these fixes ("after"), one run each, the same agent, prompts and notes, in one shuffled order, graded with the corrected grader.
- Reported are right answers, tokens and calls, whatever they are, and the tasks only one of the two got right are read. The fixes stay in either case, because a wrong total is worse than a dearer answer. If the check shows harm, the page says so.

### A fifth check, after a third review, written before any run of it

The third review found wrong totals again, in 11 of 26 new lists, for example with a refund written as a heading. So `recall` gives no totals any more: it lists the rows and says how many there are, and the agent adds up. The size limit of long lists, the spellings of a day it accepts and one sentence of the tool text changed with it.

- The same 61 tasks as in the fourth check, one run each with the new version only, the same agent, prompts and notes, graded with the grader as corrected again. It is set beside the runs of the fourth check, which were made about two hours earlier, not side by side.
- Reported are right answers, tokens and calls, whatever they are, and the tasks that only the earlier version got right are read. Totals do not come back in either case. If the check shows harm, the page says so.

**The fifth check repeated, written after it was read and before the repeat.** It gave 40 right answers, against 46 for the version before on the same tasks and 40 for the one before that. Six of the seven tasks it lost do not differ in what a list showed; in one the agent had the rows and did not add them up. One run of each task cannot tell chance from harm, so the same version runs once more on the same 61 tasks (stage `repeat`). Both runs are reported, neither replaces the other, and nothing in Brain changes between them.
