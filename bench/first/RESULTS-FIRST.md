# Is Brain first now? · results, December 23, 2026

**With one agent model on 1,356 tasks, read-only Brain, before its latest fixes, used 22.1% of the tokens of plain linked files and had the highest score of three set-ups for right answers against time and tokens: 23.43, a SQLite control 21.60, the files 7.66. SQLite had seven more right answers:** 957, Brain 950, files 949. The seconds in the score were sampled on 47 tasks. The agent model is Claude Haiku 5.5. Brain used 86% of SQLite's tokens, and that is most of its lead. The formula was registered before the first run; the seconds in it are not as registered, because 48 timed tasks were planned.

| Result, all 1,356 tasks | Brain | SQLite control | Linked files | Brain minus SQLite, score | Brain minus files, score |
| --- | ---: | ---: | ---: | ---: | ---: |
| **Recorded** (registered) | 950 right, **23.43** | 957 right, **21.60** | 949 right, **7.66** | +1.82 (+0.93 to +2.89) | +15.76 (+13.88 to +17.04) |
| Corrected grader | 952 right, 23.48 | 959 right, 21.65 | 951 right, 7.68 | +1.83 (+0.93 to +2.90) | +15.80 (+13.89 to +17.10) |
| Without the two tasks, 1,354 | 950 right, 23.45 | 957 right, 21.62 | 949 right, 7.67 | +1.83 (+0.93 to +2.90) | +15.78 (+13.89 to +17.08) |

The first line holds the recorded verdicts in the registered formula, the second those of the corrected grader. All three lines use the sampled seconds. A review after the test found that the grader had cut right answers out of the replies to two tasks; [below](#the-grader-cut-right-answers) is what happened. Rule and weights are as registered in all three lines.

**What this test cannot say**

- **That Brain's ranking is the reason.** The SQLite control differs from Brain in [more than the ranking](#what-the-sqlite-control-changes).
- **How Brain does with vectors everywhere.** [17 of the 82 histories had none](#17-of-82-histories-had-no-vectors).
- **Exact seconds.** They come from [47 tasks, not from the 1,356](#where-the-seconds-come-from).
- **How the current program does.** The version measured is the one before the fixes that followed three reviews. [Small checks](#the-version-measured-and-the-version-here) compare the versions.
- **Anything about Cognee, gbrain, Hindsight** and others that did not run here, or about other agent models.

[Protocol](PROTOCOL-FIRST.md), written before the first scored run. [Why Brain missed tasks before](CAUSES.md).

## The numbers as recorded

Score = 100 × right answers / (tasks + seconds / 30 + tokens / 10,000), as in the last test. Ranges are 95%, over whole histories.

### All tasks: 1,356 tasks, 82 histories

| Tool | Right answers | Tokens a task | Seconds¹ | Score | Brain minus it | Right answers per 100, Brain minus it | Score with loading² |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Brain** | 950 (70.1%) | 16,940 | 8.9 | **23.43** (21.39 to 25.76) | | | 22.71 |
| SQLite control | 957 (70.6%) | 19,673 | 9.0 | 21.60 (19.92 to 23.33) | +1.82 (+0.93 to +2.89) | −0.52 (−2.27 to +1.25) | 21.60 |
| Plain linked files | 949 (70.0%) | 76,699 | 13.8 | 7.66 (6.55 to 9.81) | +15.76 (+13.88 to +17.04) | +0.07 (−2.24 to +2.28) | 7.66 |

### Where Mem0 is loaded: 396 tasks, 26 histories

Neither of the two tasks with the cut answers is here, so all three results are the same.

| Tool | Right answers | Tokens a task | Seconds¹ | Score | Brain minus it | Right answers per 100, Brain minus it | Score with loading² |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Brain** | 301 (76.0%) | 14,259 | 8.6 | **28.02** (23.18 to 32.03) | | | 27.14 |
| SQLite control | 292 (73.7%) | 17,216 | 8.9 | 24.43 (20.44 to 27.39) | +3.59 (+1.95 to +5.32) | +2.27 (−0.55 to +5.45) | 24.42 |
| Mem0 | 255 (64.4%) | 21,189 | 7.8 | 19.05 (15.82 to 22.16) | +8.97 (+6.02 to +11.74) | +11.62 (+6.53 to +16.26) | 6.70 |
| Plain linked files | 292 (73.7%) | 46,463 | 11.3 | 12.24 (9.80 to 14.30) | +15.78 (+13.07 to +18.14) | +2.27 (−1.83 to +7.12) | 12.24 |

### A third of part A: 260 tasks, 47 histories

| Tool | Right answers (corrected grader) | Tokens a task | Seconds¹ | Score (corrected) | Brain minus it | Right answers per 100, Brain minus it | Score with loading² |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Brain** | 187 (188) | 16,367 | 8.9 | **24.53** (24.66) | | | 22.88 |
| SQLite control | 195 (196) | 20,220 | 8.9 | 22.60 (22.71) | +1.94 (−0.42 to +4.53) | −3.08 (−6.62 to +0.00) | 22.58 |
| Hatchery | 178 (179) | 52,637 | 12.6 | 10.24 (10.30) | +14.29 (+11.39 to +17.42) | +3.46 (−0.98 to +7.64) | 10.24 |
| Plain files, told how to answer | 186 (187) | 69,144 | 14.1¹ | 8.53 (8.58) | +16.00 (+12.90 to +18.60) | +0.38 (−4.55 to +4.89) | 8.53 |
| Plain linked files | 182 (183) | 75,621 | 14.1 | 7.75 (7.79) | +16.78 (+13.62 to +19.50) | +1.92 (−2.69 to +6.55) | 7.75 |
| No memory | 25 (25) | 1,647 | 4.1 | 7.39 (7.39) | +17.14 (+12.39 to +22.78) | +62.31 (+51.01 to +70.37) | 7.39 |

One of the two tasks is in this third. Without it (259 tasks): Brain 24.61, SQLite 22.66, Hatchery 10.26, told 8.55, files 7.77, no memory 7.42. SQLite and plain files are judged on all 1,356 tasks, as registered. On this third alone Brain's lead over SQLite is not clear, and SQLite has eight more right answers.

¹ From 47 timed tasks; the seconds of "told how to answer" are those of plain files. See [below](#where-the-seconds-come-from).
² Brain is charged for vectors on all histories, also on the 17 that had none. Charged only where they were computed it has 22.75, +1.16 (+0.30 to +2.15) over SQLite.

- **By the registered rule, with the sampled seconds,** Brain is number one among the tools that ran: the highest score; the range of its lead in score above zero against each tool on the tasks registered for that tool, by task and by history; right answers at most 0.52 in 100 below the best rival, where 3 were allowed. The rule was applied with 47 instead of 48 timed tasks.
- **Right answers alone.** Against SQLite only Brain was right on 88 tasks and only SQLite on 95, against plain files 124 and 123: no clear difference. Both ranges stay above the registered −3. Against Mem0 Brain has clearly more.
- **Loading.** Brain's vectors cost 13 milliseconds a passage on the processor, measured on three histories. Mem0's loading took 1,098 model calls and 24.7 million tokens for its 26 histories; its loading seconds were measured under load and are left out, in its favor.
- **Weights.** Brain stays first when seconds or tokens count half, once or double, in all nine combinations and all three tables. When tokens count nothing, SQLite is first (54.30 against 54.04 with seconds counted, 70.6% against 70.1% on right answers alone).
- **Without Memora**, the source nearest to what was practiced on: Brain 24.60, SQLite 22.85 (+0.71 to +3.13); against Mem0 31.45 to 21.49 (+5.27 to +13.66).

### By source: score (right answers), as recorded

| Source, tasks | Brain | SQLite | Plain files |
| --- | ---: | ---: | ---: |
| EverMemBench, 360 | 22.2 (307) | 21.4 (311) | 5.4 (303) |
| Memora, 240 | 18.1 (133) | 15.9 (127) | 5.8 (131) |
| PersonaMem-v2, 456 | 19.1 (217) | 18.7 (226) | 8.3 (220) |
| Work notes, 300 | 36.5 (293) | 30.3 (293) | 15.8 (295) |

| Where Mem0 is loaded | Brain | SQLite | Mem0 | Plain files |
| --- | ---: | ---: | ---: | ---: |
| Memora, 120 | 21.0 (74) | 19.5 (71) | 13.5 (55) | 9.3 (68) |
| PersonaMem-v2, 96 | 20.7 (49) | 16.6 (43) | 17.1 (46) | 7.8 (45) |
| Work notes, 180 | 36.7 (178) | 31.1 (178) | 23.3 (154) | 16.6 (179) |

The corrected grader adds two right answers each to Brain, SQLite and plain files on EverMemBench and changes nothing else in these two tables.
Memora's sums, counts and weekly totals: Brain 51 of 80, SQLite with the same lists 53, plain files 50.
Memora at other pass marks (0.5, 0.75, 1): Brain 157, 109, 67; SQLite 157, 105, 68; plain files 158, 100, 68.

## What the SQLite control changes

It is Brain's own server, tool text, lists, sums, size limits and index. It was meant to differ only in the ranking of `request`. It differs in more ([arms/sqlite.py](../number1/arms/sqlite.py)):

1. **Ranking:** SQLite's BM25 over the distinct words, instead of Brain's mix of vectors, words, dates, speakers and neighbors.
2. **No cut for weak matches.** Brain leaves out passages under 60% of its best score. The control goes on until its 12,000 characters are full or it has nothing left; 30 of its 1,867 answers with cites, lists aside, stayed under 6,000. With the ranking held the same, this alone makes answers longer.
3. **No mark for weaker matches.** Brain puts a line in front of passages under 80%; that line stood in 1,663 of its answers.
4. **No vectors, no model loaded at the start, and no notice** that vectors are missing. Brain gave that notice in 224 runs.

The lead of 1.8 points comes almost only from the 14% fewer tokens; the sampled seconds differ by 0.1. These tokens cannot be put down to the ranking. They may come from the cut alone. An arm with SQLite's ranking and Brain's cut did not run.
The version of Brain before these changes did not run either, so this test does not show what the new interface gained.

## 17 of 82 histories had no vectors

Vectors were computed ahead of the runs, and for 17 histories of part B that step was never done. Nobody checked before the scored run. On these Brain ranked by words alone, as an install without `brain embed` does, and told the agent so. The results above mix both.

| Tasks | Brain | SQLite | Plain files | Brain minus SQLite, score | right answers per 100 |
| --- | ---: | ---: | ---: | ---: | ---: |
| With vectors, 1,132 tasks, 65 histories | 22.54 (786) | 20.93 (788) | 7.08 (780) | +1.61 (+0.72 to +2.72) | −0.18 (−2.09 to +1.91) |
| Without, 224 tasks, 17 histories | 28.85 (164) | 25.42 (169) | 12.40 (169) | +3.43 (+0.10 to +5.64) | −2.23 (−6.93 to +1.63) |

The histories: work notes of IPFS 2019, Optech 2019 and 2023, Rust compiler team 2023, and 13 people of PersonaMem. The two rows hold different tasks and do not show what vectors are worth.

## Where the seconds come from

The seconds of the 5,244 scored runs were not used, as registered, because other work ran on the machine (load 7 to 53). They come from one pass afterwards at a load of 6 to 11: 48 tasks of part A were registered, **47 were timed**, 270 runs instead of 276. The missing one belongs to the person whose history Mem0 did not finish loading.

| Tool | Timed tasks | Whose seconds it gets |
| --- | --- | --- |
| Brain, SQLite, plain files, Hatchery, no memory | 47: 12 EverMemBench, 10 Memora, 13 PersonaMem-v2, 12 work notes | the mean of its own runs on each source, for every task of that source |
| Mem0 | 35, without the companies | the same; in its table all tools are timed on these 35 |
| Plain files, told how to answer | **0** | those of plain files |

Only 18 of the 47 timed tasks are in the third of 260. With the seconds of the scored runs, load and all, the scores are 23.25, 21.54 and 7.66. The `quiet` lines of [receipts.jsonl](receipts.jsonl) are the timed runs; `loud_seconds` in the others are the unused ones.

## The grader cut right answers

Before the judge reads a reply, known tool names, paths and cites are taken out, so that it is harder to tell the tools apart. That is a list of patterns, not a guarantee: a tool can still show in the style of a reply. For two tasks that step also cut the answer:

- `e-04/F_SH_Top04_035` asks for a web address. Part of it (`pageId=…`) looked like an internal id. Five tools had it exactly and were counted wrong.
- `e-04/F_SH_Top04_037` asks for a branch name. In backticks and with a slash it looked like the name of a stored page. Three tools had it exactly and were counted wrong.

The first version of this page named only the first task. [grade.py](../number1/grade.py) now keeps web addresses, also with capitals, and what the reference answer names: a path, a branch, an id, the target of a wiki link, also when the reply puts it in a label or adds a folder, a heading or a line number. [regrade.py](regrade.py) compares all recorded answers: for 5,233 of 5,244 the judge's text or the letter is the same and the verdict stands. The eleven others went to the judge again and all are right: the eight above, and three of plain files that had been counted right before ([regraded.jsonl](regraded.jsonl)). In `receipts.jsonl`, `passed` is the recorded verdict and `corrected` the new one. The answers of the [last test](../number1/RESULTS-NUMBER1.md) were checked the same way, all 3,328 rows of its receipts: 2,325 judged replies give the judge the same text as before, one was judged again and stays right, and the other 1,002 are letters, which no judge reads.

## The version measured, and the version here

**All numbers above belong to the version before the fixes.** [measured.patch](measured.patch) turns `src/brain_cli` of the public commit `8c77d1c` into exactly that program. The sha256 of its files is `ce0f55f389da0c26cd57c1f9d529c95d533bef859c5553a395f070e7fcdbcf56` (each name, a zero byte and the contents, in the order of the names). After the test three reviews found faults in it. The version in this repository differs in these ways:

- **No totals.** The measured version added up lists of amounts. It ignored minus signs, mixed currencies and units, counted cancelled items, and read `1,25` as 125. Two careful repairs each gave wrong totals again in the next review, the last one in 11 of 26 new lists, for example with a refund written as a heading. Brain now adds nothing up. It shows every matching row as it is written, headings too, says how many there are and how many mentions have no amount, and the agent, which can see a refund, does the sum. Tests over 34 rows that once spoiled a total and 581 lists that a model wrote ([tests/test_lists.py](../../tests/test_lists.py)) check that an answer holds nothing but the count and the rows.
- **Replies.** An assistant's reply right after a listed message was left out if it seemed to repeat it, also when it corrected it. Now it is left out only if its text is the same, letter for letter.
- **Long lists.** A list with more matches on one day than fit could not be read to its end. It now names a short mark to go on from, which does not depend on the names of folders. No list is longer than 24,000 characters, and one that is cut shows at least one row or says how to page through it.
- **`open`** returned whole passages for a range of lines, and a passage over the size limit could not be read to its end.
- **`every` with `request` or `open`** ignored the others without a word. With `open` it is refused now; with a request the answer says what was not searched.
- **Dates** such as `20260405` and `2026-W14-7` were accepted and compared as text. They now mean the day they name, like `2026-04-05`. Every other spelling is refused, also ones that the ISO standard knows, such as `2026W147` or `2026-095`.

Part of the measured answers were given with these faults, for Brain and for the SQLite control alike.

### Did the fixes hurt?

Perhaps a little. The version here had 40 and 41 right answers in two runs of 61 tasks, the intermediate build before it 46, and the one before that 40. Checks 1 to 4 each drew 61 other tasks from the 340 practice tasks, none from the 1,356, and ran two versions side by side, with the corrected grader ([check.py](check.py), [check-receipts.jsonl](check-receipts.jsonl)). Checks 1 to 3 compare with the measured version, check 4 with the version of check 3. Check 5 ran the version here alone on the tasks of check 4 and is set beside the intermediate build's runs of the same day.

| Check, 61 tasks each | Right, before | Right, after | Difference | Tokens a task, before | Tokens a task, after | Difference |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1. First fixes with a new tool text, dropped | 43 | 40 | −3 (−9 to +3) | 14,453 | 18,978 | +4,525 (+831 to +9,053) |
| 2. Measured tool text, `every` with a request refused, dropped | 46 | 41 | −5 (−13 to +2) | 15,295 | 18,652 | +3,357 (+288 to +7,670) |
| 3. After the first review, replaced | 36 | 38 | +2 (−2 to +6) | 15,024 | 15,516 | +492 (−2,436 to +3,262) |
| 4. After the second review: an intermediate build, replaced | 40 | 46 | +6 (0 to +12) | 21,975 | 18,089 | −3,886 (−7,829 to −547) |
| **5. After the third review: the version here** | **46** | **40** | −6 (−12 to −1) | 18,089 | 19,457 | +1,368 (−574 to +3,655) |
| 5, run once more | 46 | 41 | −5 (−10 to +0) | 18,089 | 21,223 | +3,134 (−556 to +8,387) |

Ranges are 95%, by task (10,000 resamples, seed 1222). The version of the second check also ran on the tasks of the first: 43 right as before, 16,523 tokens a task.

- **What cost the tokens in checks 1 and 2.** The agent often sends a request together with a list. The measured version ignored the request without a word. Refusing such a call made the agent pay for another turn. Now it gets the list, and the first line says that the request was not searched. Only `every` with `open` is refused.
- **Check 5 cannot rule out a loss.** Both runs of the version here are below the intermediate build, the first one by more than chance usually makes. Against the build before that one it is level: 40 and 41 to 40 right, 19,457 and 21,223 to 21,975 tokens. The two builds differ only in lists, the spelling of days and one sentence of the tool text. Of the 11 tasks lost in the first or the second run, three had asked for a list in it. On one the first list was the same as before, and in the other run the agent asked for one too broad to show. On one the agent saw 171 of 215 rows, did not ask for the rest and did not add; in the other run it added them and was right. On one it added all but a $3 coffee bought the day before the period, $801.28 for the expected $804.28. The other eight show no list.
- **Check 4 is no proof of a gain.** Most of its tasks were answered with about the same tokens (median difference −163); a few expensive runs make the average, and 61 tasks move by chance. Neither of the two tasks that only the older version got right used a list, so the changes to lists did not cause them.
- **What the totals did in it.** The older version gave a sum in 15 of its 61 runs, the intermediate build in none. On one task the older sum was $776.46, because it left out purchases in messages that also named a budget; the agent repeated it. With the rows alone it came to the right $804.28.
- **Lists read to their end.** The repaired versions ran 183 times in checks 3 and 4. In 18 of these runs a list was cut or too long to show, and in 1 the agent went on with `after`. So the repair of long lists hardly plays a part here.
- **What this does not show.** 61 tasks can only show a large harm. The third check was to be the last; the fourth and the fifth were added after the next two reviews and [written down](PROTOCOL-FIRST.md) before they ran, and so was the repeat of the fifth after its first run was read. The measured version was chosen on these practice tasks. The numbers of the test above must not be used for the version here; they were not measured with it.

## What changed in Brain for this test

1. `recall` takes `every`: names or phrases, and returns the passages that have them, one line each in date order, with the number of matches, whether all are shown, and (in the measured version) sums. The agent used it in 455 of 1,356 runs, in 18 of these alone.
2. `brain mcp` offers `recall`, `remember` and `sync` by default. The public version before it, `8c77d1c`, offered eight tools, and a version in between, never published, nine. `open` also reads a whole note or a range of lines from the index. Whether anything is lost without `read_note` was not tested.
3. A heading once in an answer with ranked passages (lists show no headings), and a tool text with six sentences on how to answer.

No language model writes anything at loading. The optional vectors come from a small local model that reads the passages.

Tried in practice and dropped, because the versions with it did no better: weaker matches cut to one line, newest first, a line that says nothing else comes close, a cap on weaker matches.
On the 340 practice tasks the old Brain had 211 right answers at 27,900 tokens a task; seven versions tried on the way had 209 to 230 at 15,800 to 20,000, and the last two before the test 226 and 227 at about 17,000. The versions differ in several things at once, so this does not show what any one of them is worth.

## A critic's page: how I would attack this

1. **The measure rewards cheap answers.** Whoever counts only right answers sees no clear order, with SQLite seven ahead. The formula was fixed before, and an agent without memory scores nearly as much as plain files on it.
2. **Take Brain's name off and little changes.** A thin SQLite search with the same tool text and lists shows no clear difference in right answers and takes 16% more tokens.
3. **The maker built the test.** Code, practice, questions and protocol come from one hand. Three sources of four are public sets by others; 300 work-note questions are ours, written and checked by the model that also judges.
4. **The tasks are not a sample of anything.** The sources were chosen by hand, the people of Memora and the three companies are all that were left, and only within that were people and questions drawn at random, or written for the notes. The weights are what was at hand. No history, person or task was used in practice or in the last test, but 162 of Memora's 240 questions have the wording of an earlier one, about another person, and only 1,225 of the 1,356 wordings are distinct. The agent model had already answered 222 of the work-note questions once, without notes, to weed out those it knows.
5. **Practice came from the same public sets.** Two sentences of the tool text (weeks may start on Sunday or Monday; a task's days count the first and the last) were written after practice tasks failed on exactly that.
6. **Not the same conditions for all.** Only Brain, SQLite and `told` were given the six sentences on how to answer. `told` had 186 right against 182 for plain files without them, on 260 tasks. Mem0 and Hatchery were not tried with them. Size limits differ: Brain's lists may hold 24,000 characters, a call to Hatchery 12,000.
7. **Tool errors stay in.** Hatchery's SQL tool returned 210 errors in 111 of its 260 runs (75 of the 111 were right), plain files 24 in 19 runs, `told` 6 in 5.
8. **Mem0 may do better in another set-up.** Its best was not measured. Batches of up to 20,000 characters, Haiku 5.5 for extraction, a local embedder, a thin wrapper instead of its cloud server. It ran on 26 of the 47 histories of part A, which were not drawn at random: the three companies and 17 people were left out beforehand because loading is slow, and one more was not finished: 24 of its loading calls failed. The result says nothing about Mem0's paid service.
9. **Not everybody ran.** gbrain and Hindsight were clearly behind the *old* Brain and were not run again. **Cognee was not clearly behind it, and was not run either.** Graphiti, Letta, Honcho, Supermemory, Bilinc and Graphon could not be run in the last test. Hatchery ran on a third of part A.
10. **Read-only.** `remember` and `sync` were hidden, because the histories are frozen. A normal setup offers them too; what that costs was not measured.
11. **One agent model**, Claude Haiku 5.5 at medium effort.
12. **82 histories are not 82 strangers.** They are 68 people, companies and repositories. 618 of the tasks are choices between four replies, where guessing gets a quarter.
13. **The order of events rests on our word.** The code was frozen and the rules were written down before the first scored run, by local records: the registration was saved in the same second in which the first run began, and formula and rule are those of the last test. The public history was put together afterwards and cannot prove it.

## Faults and changes after the protocol

- The three faults above: the grader, the missing vectors, the timed task that is missing.
- One of the 27 histories planned for Mem0 (`p-670`, 8 tasks) was not loaded at the cut-off and is left out of that table for all.
- 56 grades were read with the tools hidden: one disagreement, the first cut answer above. In three more, Memora's checks fail a reply that I would accept, which is an opinion, because it names an old taste as replaced.
- 5,244 scored runs, none crashed, none repeated.

## What is still weaker

- **Personal hints in passing** (PersonaMem): 217 of 456 right, SQLite's plain word search 226, no clear difference. The misses alone do not say whether search or the agent is the cause. In [earlier runs](CAUSES.md) a half sentence in a long draft was often not returned.
- **Recommendations** from changing tastes: Brain 28 of 80, SQLite 25, plain files 30.
- **Sums** are left to the agent, which can miss a row or add wrongly. A list shows neither the heading above a row nor the lines beside it: a "Refunded." on a line of its own is seen only by an agent that opens the place.
- **Seconds against Mem0:** 0.8 fewer for Mem0 in the table above, which gives every task the mean of its source. On the 35 tasks that were timed for both it is 7.8 against 8.7.

## Repeat it

You need Linux, git, curl, `uv`, npm (for Hatchery), Python 3.11 or later with `numpy`, Claude Code signed in, and about 10 GB. Two folders hold everything: the last test's and this one's. Steps 1 and 2 without the lines marked "model" were run again on December 23 from an empty folder: with the questions of the recorded run in place, `tasks.jsonl` came out with the registered sha256, and all eight job lists as they were. Questions on work notes are written by a model, so yours will differ, and so will the lists drawn from them. Steps 4 to 8 start about 6,100 agents on your account, and the judge, the question writer and Mem0 add thousands of calls.

    cd bench/first
    export NUMBER1_RUN=/a/folder/on/a/large/disk NUMBER1_LAST=/another/folder
    # 1. The data, and the lists of the last test, because draw.py leaves out its people
    python prepare.py data
    NUMBER1_RUN=$NUMBER1_LAST python ../number1/corpora.py
    NUMBER1_RUN=$NUMBER1_LAST python ../number1/noteqs.py pilot-n1 12    # model
    for name in council openjs goals optech; do NUMBER1_RUN=$NUMBER1_LAST python ../number1/noteqs.py n-$name 37; done    # model
    python prepare.py last
    # 2. Histories, tasks and job lists of this test: one (part A, 3,120 runs), two (part B, 1,728), mem0 (404), quiet (276)
    python draw.py practice; python draw.py test; python draw.py more
    python ../number1/noteqs.py n-tsc23 20    # model
    for name in lang21 langdesign triage21 ipfs18 optech21 optech24 triage23 ipfs19 optech19 optech23; do python ../number1/noteqs.py n-$name 30; done    # model
    python prepare.py practice    # practice.jsonl, the 340 practice tasks
    python prepare.py mem0        # mem0-histories.txt, and Mem0 with its models
    python plan.py
    # 3. The tools, and every history loaded into them. envs/first is Brain as measured, made from measured.patch
    python prepare.py tools
    python ../number1/arms/brain.py load $(ls $NUMBER1_RUN/corpora)    # index and vectors; gpu_vectors.py is faster
    python ../number1/arms/hatchery.py load $(cut -d" " -f2 $NUMBER1_RUN/jobs-one.txt $NUMBER1_RUN/jobs-quiet.txt | cut -d/ -f1 | sort -u)
    python mem0_many.py 4 $(cat $NUMBER1_RUN/mem0-histories.txt)       # model; 4 histories side by side
    ls $NUMBER1_RUN/stores/brain | grep -c json    # must be the number of folders in corpora. Here 17 had no vectors, and nobody had checked
    for h in $(cat $NUMBER1_RUN/mem0-histories.txt); do [ -f $NUMBER1_RUN/stores/mem0/$h.json ] || echo " $h/"; done > $NUMBER1_RUN/missing.txt
    for list in mem0 quiet; do grep -vFf $NUMBER1_RUN/missing.txt $NUMBER1_RUN/jobs-$list.txt > $NUMBER1_RUN/jobs-$list-run.txt; done    # 396 and 270 runs here
    # 4. The scored runs
    python ../number1/run.py final --jobs $NUMBER1_RUN/jobs-one.txt --ordered
    python ../number1/run.py final --jobs $NUMBER1_RUN/jobs-two.txt --ordered
    python ../number1/arms/mem0.py start
    python ../number1/run.py final --jobs $NUMBER1_RUN/jobs-mem0-run.txt --ordered
    # 5. Grading, after all three lists; it takes up whatever has no grade yet. The recorded result came from the grader before its correction
    python ../number1/grade.py final
    # 6. Seconds: a run starts only at a load of at most 12 and is thrown away and repeated if the load is higher at its end
    python ../number1/run.py quiet --jobs $NUMBER1_RUN/jobs-quiet-run.txt --ordered --workers 2 --quiet 12
    python ../number1/arms/mem0.py stop
    python speed.py     # loading.json: passages of each history, seconds a passage
    # 7. Tables. With your own grades there is nothing to correct: empty regraded.jsonl first, or keep it when you read the recorded runs
    : > regraded.jsonl
    python tables.py; python extra.py
    # 8. The checks after the fixes. fixed is made from third-check.patch, again from this repository. The first two versions of
    #    the fixes were dropped and are not here, so checks 1 and 2 can only be repeated with the version of the third, and the build of check 4 is not here either. rows is this version
    python check.py draw; python check.py again; python check.py last; python check.py fourth; python check.py fifth
    for stage in check again last fifth; do
      python ../number1/run.py $stage --tasks $NUMBER1_RUN/practice.jsonl --jobs $NUMBER1_RUN/jobs-$stage.txt --ordered
      python ../number1/grade.py $stage --tasks $NUMBER1_RUN/practice.jsonl
    done
    python check.py report

`regrade.py RECORDED OUT` is what corrected the recorded grades; it needs the recorded replies.

[receipts.jsonl](receipts.jsonl) holds every scored and timed run with both verdicts, tokens, calls and seconds, and [loading.json](loading.json) what the loading column is made of. **Not here:** tasks, replies and the judge's reasons, because they hold text of the data sets. So the scores can be recomputed from the receipts (`tests/test_first_results.py` does it), the grades cannot.
