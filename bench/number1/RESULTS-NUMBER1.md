# Which memory tool is number one, on new tasks · results, December 22, 2026

**Nobody may say it yet, Brain included.** On 413 tasks no maker of Brain had used, Brain has the highest combined score of the six tools that ran on all of
them (17.75, next SQLite 15.57), clearly ahead of each. On the 114 tasks that the tools with a language model for loading also ran, it is first again, but not clearly ahead of
Mem0 (18.74 against 18.31, difference −2.47 to +3.57) or Cognee. The [protocol](PROTOCOL-NUMBER1.md) asked for a clear lead over every tool that ran.

**Second look, added after that result was seen.** Mem0 also loaded two more note folders, and Brain and Mem0 ran on their 74 tasks side by side: Brain 22.41 (72 passed), Mem0 16.12 (60 passed), +2.19 to +10.32.
Together with the subset, 188 tasks, Brain leads by 3.01, +0.47 to +5.62 by task but −1.57 to +6.68 by history. That speaks for Brain, and it does not repair the registered result.

**What moves the answer.**

- *Weights.* On all tasks Brain stays first when time or tokens count half or double. On the subset Mem0 is level with it when time counts double, and ahead when tokens also count half (23.04 against 22.66).
- *Loading.* If each tool's loading is charged to these questions alone, SQLite leads on all tasks (15.57 against 14.62), because Brain spent 3.2 hours computing vectors on a crowded processor.
  Mem0, Cognee and Hindsight drop to 3.35, 3.99 and 1.60 on the subset, because a model read the histories first.
- *Passes alone.* Plain files passed the most: 326 of 413 against 314, and 94 against 83 on the subset. They need 2.8 times Brain's tokens on all tasks and 1.8 times on the subset.

## The numbers

### All tasks: 413 tasks, 24 histories

| Tool | Passed | Tokens a task | Seconds | Combined (95%) | Brain minus it, by task | by history | Loading: model calls, tokens, seconds | Combined with loading |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| brain | 314 (76.0%) | 28,197 | 13.91 | 17.75 (16.27 to 19.30) |  |  | 0, 0, 11,363 | 14.62 |
| sqlite | 301 (72.9%) | 32,654 | 12.46 | 15.57 (13.99 to 17.24) | +2.18 (+0.90 to +3.39) | +0.75 to +3.02 | 0, 0, 0 | 15.57 |
| hatchery | 312 (75.5%) | 59,154 | 13.83 | 10.24 (8.06 to 12.53) | +7.51 (+5.43 to +9.64) | +2.79 to +9.48 | 0, 0, 19 | 10.24 |
| files | 326 (78.9%) | 79,871 | 14.56 | 8.33 (7.31 to 9.50) | +9.42 (+8.04 to +10.78) | +4.29 to +11.56 | 0, 0, 0 | 8.33 |
| none | 39 (9.4%) | 1,498 | 4.99 | 7.18 (5.15 to 9.38) | +10.57 (+8.08 to +13.05) | +5.82 to +16.17 | 0, 0, 0 | 7.18 |
| gbrain | 282 (68.3%) | 88,458 | 13.94 | 6.62 (5.73 to 7.61) | +11.13 (+9.90 to +12.39) | +6.86 to +12.91 | 0, 0, 3,128 | 6.46 |

### Subset, all tools: 114 tasks, 8 histories

| Tool | Passed | Tokens a task | Seconds | Combined (95%) | Brain minus it, by task | by history | Loading: model calls, tokens, seconds | Combined with loading |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| brain | 83 (72.8%) | 23,699 | 15.43 | 18.74 (15.91 to 21.73) |  |  | 0, 0, 2,839 | 15.44 |
| mem0 | 76 (66.7%) | 22,591 | 11.46 | 18.31 (15.60 to 21.25) | +0.44 (-2.47 to +3.57) | -3.93 to +4.25 | 346, 7,137,382, 34,195 | 3.35 |
| sqlite | 82 (71.9%) | 28,202 | 14.00 | 16.78 (14.06 to 19.81) | +1.97 (-0.09 to +3.91) | +0.13 to +3.21 | 0, 0, 0 | 16.78 |
| hatchery | 91 (79.8%) | 37,705 | 14.26 | 15.22 (12.88 to 17.85) | +3.53 (+1.17 to +5.75) | -0.48 to +7.61 | 0, 0, 6 | 15.21 |
| cognee | 68 (59.6%) | 25,101 | 12.55 | 15.18 (11.93 to 18.84) | +3.56 (-0.27 to +7.27) | -2.98 to +9.05 | 384, 8,399,528, 12,492 | 3.99 |
| files | 94 (82.5%) | 43,733 | 12.47 | 14.24 (12.25 to 16.45) | +4.50 (+2.14 to +6.91) | +0.76 to +8.34 | 0, 0, 0 | 14.24 |
| hindsight | 81 (71.1%) | 41,528 | 11.31 | 12.85 (10.95 to 14.91) | +5.90 (+3.30 to +8.49) | +3.16 to +9.19 | 2,223, 33,675,880, 32,211 | 1.60 |
| gbrain | 79 (69.3%) | 60,567 | 13.70 | 9.22 (7.57 to 11.07) | +9.52 (+7.03 to +12.03) | +3.72 to +14.30 | 0, 0, 832 | 8.93 |
| none | 5 (4.4%) | 1,343 | 5.44 | 3.33 (0.67 to 6.62) | +15.41 (+11.12 to +19.54) | +0.38 to +22.03 | 0, 0, 0 | 3.33 |

### All tasks without the eight faulty ones: 405 tasks, 24 histories

| Tool | Passed | Tokens a task | Seconds | Combined (95%) | Brain minus it, by task | by history | Loading: model calls, tokens, seconds | Combined with loading |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| brain | 314 (77.5%) | 28,302 | 13.96 | 18.05 (16.51 to 19.65) |  |  | 0, 0, 11,363 | 14.82 |
| sqlite | 300 (74.1%) | 32,665 | 12.41 | 15.83 (14.18 to 17.54) | +2.22 (+0.92 to +3.47) | +0.75 to +3.08 | 0, 0, 0 | 15.83 |
| hatchery | 304 (75.1%) | 59,993 | 13.90 | 10.06 (7.91 to 12.33) | +7.99 (+5.92 to +10.05) | +3.74 to +9.74 | 0, 0, 19 | 10.06 |
| files | 318 (78.5%) | 80,896 | 14.67 | 8.20 (7.15 to 9.31) | +9.85 (+8.50 to +11.24) | +5.07 to +11.84 | 0, 0, 0 | 8.20 |
| none | 39 (9.6%) | 1,506 | 4.99 | 7.31 (5.22 to 9.53) | +10.74 (+8.15 to +13.33) | +5.85 to +16.79 | 0, 0, 0 | 7.31 |
| gbrain | 281 (69.4%) | 89,294 | 13.97 | 6.67 (5.78 to 7.71) | +11.38 (+10.11 to +12.69) | +7.06 to +13.20 | 0, 0, 3,128 | 6.51 |

### Subset without the eight faulty ones: 106 tasks, 8 histories

| Tool | Passed | Tokens a task | Seconds | Combined (95%) | Brain minus it, by task | by history | Loading: model calls, tokens, seconds | Combined with loading |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| brain | 83 (78.3%) | 23,759 | 15.74 | 20.08 (17.17 to 23.17) |  |  | 0, 0, 2,839 | 16.34 |
| mem0 | 73 (68.9%) | 23,195 | 11.37 | 18.62 (15.76 to 21.58) | +1.45 (-1.49 to +4.60) | -3.93 to +7.80 | 346, 7,137,382, 34,195 | 3.25 |
| sqlite | 81 (76.4%) | 27,910 | 13.94 | 17.96 (15.05 to 21.17) | +2.12 (-0.07 to +4.19) | -0.03 to +3.29 | 0, 0, 0 | 17.96 |
| cognee | 68 (64.2%) | 25,370 | 12.60 | 16.21 (12.79 to 20.12) | +3.86 (-0.30 to +8.00) | -3.56 to +9.65 | 384, 8,399,528, 12,492 | 4.06 |
| hatchery | 83 (78.3%) | 39,294 | 14.57 | 14.46 (12.22 to 17.03) | +5.61 (+3.66 to +7.45) | +1.77 to +8.31 | 0, 0, 6 | 14.46 |
| files | 86 (81.1%) | 44,921 | 12.73 | 13.71 (11.70 to 15.97) | +6.36 (+4.21 to +8.63) | +1.87 to +9.01 | 0, 0, 0 | 13.71 |
| hindsight | 75 (70.8%) | 42,546 | 11.48 | 12.55 (10.68 to 14.66) | +7.52 (+4.94 to +10.13) | +3.98 to +10.42 | 2,223, 33,675,880, 32,211 | 1.49 |
| gbrain | 78 (73.6%) | 61,657 | 13.79 | 9.65 (7.92 to 11.67) | +10.43 (+7.89 to +13.01) | +3.72 to +15.10 | 0, 0, 832 | 9.33 |
| none | 5 (4.7%) | 1,361 | 5.51 | 3.57 (0.72 to 7.08) | +16.50 (+12.06 to +20.84) | +0.38 to +24.22 | 0, 0, 0 | 3.57 |

### Second look: 74 tasks, 2 histories

| Tool | Passed | Tokens a task | Seconds | Combined (95%) | Brain minus it, by task | by history | Loading: model calls, tokens, seconds | Combined with loading |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| brain | 72 (97.3%) | 22,790 | 31.90 | 22.41 (19.91 to 24.93) |  |  | 0, 0, 2,190 | 18.26 |
| mem0 | 60 (81.1%) | 28,168 | 36.35 | 16.12 (12.71 to 19.91) | +6.28 (+2.19 to +10.32) | +2.26 to +10.83 | 165, 4,031,655, 10,876 | 5.27 |

### Subset and second look together: 188 tasks, 10 histories

| Tool | Passed | Tokens a task | Seconds | Combined (95%) | Brain minus it, by task | by history | Loading: model calls, tokens, seconds | Combined with loading |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| brain | 155 (82.4%) | 23,341 | 21.91 | 20.28 (18.30 to 22.32) |  |  | 0, 0, 5,029 | 16.64 |
| mem0 | 136 (72.3%) | 24,786 | 21.26 | 17.28 (15.02 to 19.59) | +3.01 (+0.47 to +5.62) | -1.57 to +6.68 | 511, 11,169,037, 45,071 | 3.99 |

### The same without the eight faulty tasks: 180 tasks, 10 histories

| Tool | Passed | Tokens a task | Seconds | Combined (95%) | Brain minus it, by task | by history | Loading: model calls, tokens, seconds | Combined with loading |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| brain | 155 (86.1%) | 23,360 | 22.38 | 21.09 (19.09 to 23.20) |  |  | 0, 0, 5,029 | 17.18 |
| mem0 | 133 (73.9%) | 25,239 | 21.64 | 17.41 (15.10 to 19.86) | +3.69 (+1.08 to +6.35) | -1.45 to +8.14 | 511, 11,169,037, 45,071 | 3.93 |

`none` is no memory tool, the floor. SQLite's seconds for building its word index are not counted, they are a few a history. gbrain's vectors were computed on the graphics card.
Loading was done on a crowded machine.

### By source, combined (passed)

| Source | brain | sqlite | hatchery | files | gbrain | none |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| EverMemBench, 130 | 18.6 (121) | 15.5 (114) | 7.9 (108) | 5.6 (112) | 5.2 (102) | 12.2 (21) |
| Memora, 60 | 8.4 (23) | 4.6 (14) | 7.6 (30) | 5.3 (30) | 2.3 (13) | 5.0 (4) |
| PersonaMem-v2, 75 | 12.2 (34) | 12.2 (35) | 8.4 (29) | 8.4 (37) | 8.7 (32) | 8.7 (9) |
| Work notes, 148 | 24.1 (136) | 22.6 (138) | 15.4 (145) | 16.2 (147) | 10.0 (135) | 2.7 (5) |

On the subset:

| Source | brain | mem0 | sqlite | hatchery | cognee | files | hindsight | gbrain | none |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Memora, 15 | 5.0 (4) | 8.8 (5) | 3.3 (3) | 4.7 (5) | 2.0 (1) | 4.1 (5) | 2.0 (2) | 1.7 (2) | 0.0 (0) |
| PersonaMem-v2, 25 | 13.9 (14) | 16.5 (12) | 13.5 (13) | 10.2 (12) | 17.4 (13) | 10.3 (15) | 8.2 (9) | 9.7 (12) | 11.3 (4) |
| Work notes, 74 | 24.8 (65) | 20.6 (59) | 21.8 (66) | 19.8 (74) | 16.7 (54) | 18.9 (74) | 16.6 (70) | 10.6 (65) | 1.1 (1) |

### Weights: seconds and tokens counted half or double, combined

| Seconds, tokens | brain | sqlite | hatchery | files | gbrain | none | Subset: brain | mem0 | sqlite | cognee |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| × 0.5, × 0.5 | 28.8 | 25.7 | 18.0 | 15.1 | 12.1 | 8.2 | 29.81 | 28.73 | 27.21 | 24.21 |
| × 0.5, × 1 | 18.8 | 16.3 | 10.6 | 8.6 | 6.8 | 7.7 | 20.07 | 19.32 | 17.74 | 16.04 |
| × 0.5, × 2 | 11.1 | 9.4 | 5.8 | 4.6 | 3.6 | 6.8 | 12.14 | 11.68 | 10.46 | 9.58 |
| × 1, × 0.5 | 26.5 | 23.9 | 17.1 | 14.4 | 11.6 | 7.6 | 26.97 | 26.54 | 25.00 | 22.31 |
| × 1, × 1 | 17.8 | 15.6 | 10.2 | 8.3 | 6.6 | 7.2 | 18.74 | 18.31 | 16.78 | 15.18 |
| × 1, × 2 | 10.7 | 9.2 | 5.7 | 4.5 | 3.6 | 6.4 | 11.64 | 11.30 | 10.12 | 9.26 |
| × 2, × 0.5 | 22.8 | 21.0 | 15.5 | 13.2 | 10.7 | 6.7 | 22.66 | 23.04 | 21.51 | 19.29 |
| × 2, × 1 | 16.0 | 14.3 | 9.6 | 7.9 | 6.3 | 6.4 | 16.55 | 16.57 | 15.13 | 13.72 |
| × 2, × 2 | 10.0 | 8.7 | 5.5 | 4.4 | 3.5 | 5.8 | 10.76 | 10.61 | 9.50 | 8.70 |


## What went wrong, and what a critic would say

1. **The formula.** It rewards cheap answers so much that an agent with *no memory*, which passed 39 of 413, scores 7.18, above gbrain with 282 passes and close to plain files with 326.
   Whoever cares only about right answers should read the passes: there Brain is second to plain files.
2. **Eight tasks are faulty.** They ask for the date of notes that have none in their text. The loader had made one up, and only some tools were told. Brain, SQLite and gbrain could not know
   it. The registered result keeps them. Without them the order at the top and the verdict are the same.
3. **The 148 work-note questions are ours**, written and checked by Claude Sonnet 5.6, which is also the judge. No search tool took part, and Brain does not stand out on them.
4. **The rivals with a model ran on 114 tasks, not on 413,** in settings below what their makers intend: larger batches (Mem0, Cognee), no reranker (Hindsight), a smaller
   embedder and fewer results (Cognee), free embeddings and no reranker (gbrain), a shorter answer limit (Hatchery). Their numbers say what they do here, on a processor without a graphics card, with Claude Haiku 5.5.
5. **Seconds were measured on a machine shared with other jobs.** All tools ran side by side in one shuffled order, so the comparison is fair, but the seconds are not what a quiet machine gives.
6. **Memora's pass mark (FAMA 0.6) is our choice.** At 0.5 and 1 Brain is behind plain files and Hatchery on Memora, as at 0.6; at 0.75 it equals Hatchery.
7. Brain ran with its optional vectors, not the plain install.

## Grades read by hand

72 judged replies, drawn over all tools and both verdicts, tools hidden. Going by the written rules I disagreed with one (a duration of "6 days, or 7 counting both ends"
where 7 was expected; the tool was gbrain). In four more, Memora's own checks fail a reply that is right in a person's eyes, because it mentions an old value as replaced: two of Brain, one of SQLite, one of gbrain. Two of the
72 rest on the faulty date questions.

## Second agent model

Claude Sonnet 5.6 as the agent, 120 tasks drawn at random, the three best tools of the full test. The order holds, the gaps do not stand clear of chance:

| Tool | Passed | Tokens a task | Seconds | Combined (95%) | Brain minus it, by task |
| --- | ---: | ---: | ---: | ---: | ---: |
| Brain | 107 (89.2%) | 35,345 | 11.84 | 18.09 (13.77 to 23.42) | |
| Hatchery | 105 (87.5%) | 36,934 | 10.51 | 17.35 (14.20 to 20.49) | +0.74 (−2.84 to +4.51) |
| SQLite | 102 (85.0%) | 35,567 | 11.21 | 17.24 (13.73 to 21.15) | +0.85 (−0.76 to +3.29) |

## Why Brain is not clearly first

- **Sums and counts.** "How much did I spend on food this month" needs every mention. Brain returns the best few and cuts the rest. On Memora's 20 reasoning tasks it passed 9, plain files 15, Hatchery 13.
  Of 15 tasks that both of those passed and Brain failed (without the faulty eight), 8 are such sums, counts or weekly totals.
- **Tokens.** Brain takes three model turns a task, like Mem0 (2.6). Its seven tools put 3,339 tokens in front of every turn; Mem0's take 2,003, Cognee's 1,535. The agent also made 403 calls to `search`, `why`, `ask` and
  `recent`, about 7,000 characters each, beside 629 to `recall`.
- **Headings.** In chats of short messages the note's title is printed in front of every passage and is often as long as the message.

### Three changes, tried on 62 throwaway tasks, three times each

| Change | Passed of 186 | Tokens a task | Combined | Against Brain as it is |
| --- | ---: | ---: | ---: | ---: |
| Brain as it is | 111 | 20,206 | 17.28 | |
| 1. Serve only `recall` and `read_note` (a setting that exists) | 108 | 15,130 | 19.61 | +0.32 to +4.40 |
| 2. Also print a heading once per answer | 106 | 14,181 | 19.82 | +0.56 to +4.54 |
| 3. Also a tool that lists every match in date order | 103 | 16,992 | 17.72 | −1.48 to +2.43 |

The first is the smallest change that could win: no code, a quarter fewer tokens. Passes fell a little in all three, within chance. The third did not
help as written, so the sums are still open. Nothing was merged, and the closed test was not scored again. The changes are in [arms/trial.py](arms/trial.py).

## Not run

| Tool | What stopped it | Published score, and by whom |
| --- | --- | --- |
| Graphiti (Zep) 1.0.1 | works, but 605 model calls and 42 minutes for one history of 160,000 characters | Zep: 94.7% on LoCoMo, by Zep, no answer files |
| Letta | today's product keeps memory that its own agent writes, and that step accepts only a network model interface | 28.3 on MemoryAgentBench, by that paper's authors |
| Honcho 3.9.0 | works on small histories; after an hour not two histories of 160,000 characters were loaded | 68.5% on DolphinBench, by Mem0 |
| Supermemory server 0.0.9 | its memory needs a paid model interface; its search-only mode did not finish loading a test history | 83.0% on DolphinBench by itself, 59.2% by Mem0 |
| Bilinc 2.7.7 | hosted only, needs an account | 73.8% on DolphinBench, by itself |
| Graphon | hosted only, needs a key | 84.0% on DolphinBench, by itself |

The published scores come from other tasks, agents and judges and cannot be set beside the numbers above. They were taken from a list gathered beforehand and from
`bench/dolphin/RESULTS.md`, and were not checked again.

## Repeat it

    python corpora.py                 # histories and public tasks (data under RUN in claude_cli.py)
    python noteqs.py n-council 37     # work-note questions; also n-openjs, n-goals, n-optech
    python arms/TOOL.py load HISTORY  # for every tool; `start` where it is a service
    python run.py main --arms ...     # agents
    python grade.py main && python tables.py

[receipts.jsonl](receipts.jsonl) holds every scored run without any text. The tasks and replies stay outside the repository.
