# Agent-memory retrieval benchmarks

## One ranking for every benchmark, December 22, 2026

`brain mcp`'s `recall` now uses a single ranking, scored here with `--config recall`. The sections below describe the
separate profiles that came before it. Their code is at commit `8c77d1c`.

| Test questions | BM25 | Best earlier profile | `recall` |
| --- | ---: | ---: | ---: |
| LongMemEval-S, 367, all needed sessions in five | 83.11% | **94.28%** (346) | 93.73% (344) |
| LoCoMo, 1,303, share of needed turns in five | 46.47% | 68.45% | **71.94%** |
| LoCoMo, 1,303, share of needed turns in 25 | 64.20% | 79.41% | **86.51%** |
| BEAM 100K and 500K, 984, share of needed messages in five | 34.32% | 40.93% | **51.43%** |

LongMemEval-S is a loss of two questions. gbrain's published receipt has 352 of the same 367 (95.91%), and its own
full run has 451 of 470 (95.96%). In the agent
runs a search took a median of 0.3 seconds on a busy machine's processor. The earlier profiles took 8.6 and 5.3 seconds here. The ranking was chosen on calibration
questions, frozen, and then scored. One LongMemEval-S attempt crashed before scoring, and a second look with
relative dates scored 342 and was dropped. All attempts are in the [ledger](bench/memory-test-runs.jsonl). [Method, agent
results and other systems' numbers](bench/dolphin/RESULTS.md)

## Verdict

Brain recovered all gold sessions in the top five for **346 of 367**
LongMemEval-S test questions, up from **340**. The matched gbrain receipt
has **352** successes. Across eight held-out LoCoMo conversations, scoring
each turn in its own right alongside neighboring turns raised fractional
turn recall@5 from **64.80% to 68.45%**.
[Held-out run ledger](bench/memory-test-runs.jsonl)

## Calibration protocol, December 9, 2026

The held-out histories and questions retain the original ordering. The
calibration loader removes sessions found anywhere in a held-out history,
even as distractors. It drops calibration cases that lose any gold session.
The resulting sets have 53 scored LongMemEval-S questions and 233 scored
LoCoMo questions. The loader checks release checksums and split digests,
and scans benchmark and ranker string literals for held-out material.
[Splits and leak guard](SPLITS.md)

The LongMemEval selection order is session all@5, fractional session
recall@5, session all@10, then session nDCG@10. The LoCoMo selection order
is fractional turn recall@5, fractional turn recall@25, then turn nDCG@10.
The benchmark measures the original configuration on calibration alongside
the new profiles. Each profile selected for held-out evaluation consumes
one attempt in the ledger.

The session profiles widen Potion retrieval from 75 to 180 candidate
passages and raise the number of notes eligible for MiniLM reranking from
24 to 36. Some profiles give MiniLM the adjoining redacted passages or
blend the scores of the passage and its context. The LoCoMo profiles test
48 turn candidates at the same stage. Both datasets also evaluate a
temperature-scaled sigmoid on MiniLM logits in place of per-query min-max
scaling. The evidence citation always points to the scored passage.

### LongMemEval-S calibration

| Profile | Scored | Session all@5 | Fractional session recall@5 | Session all@10 | Session nDCG@10 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original Rust + MiniLM (`rust-rerank`) | 53 | 94.34% | 97.17% | 94.34% | 97.08% |
| Wide, 50% reranker (`session-wide`) | 53 | 94.34% | 97.17% | 94.34% | 97.08% |
| Wide, 75% reranker (`session-wide-75`) | 53 | 94.34% | 97.17% | 96.23% | 97.58% |
| Passage windows, 50% reranker (`session-window`) | 53 | 94.34% | 97.17% | 94.34% | 94.32% |
| Passage windows, 75% reranker (`session-window-75`) | 53 | 94.34% | 97.17% | 96.23% | 94.68% |
| Passage and window blend (`session-mixed`) | 53 | 94.34% | 97.17% | 94.34% | 97.08% |
| Temperature-scaled logits (`session-logit`) | 53 | 94.34% | 97.17% | 94.34% | 95.28% |

`session-wide-75` is the sole new LongMemEval-S test profile. All profiles
retrieved every gold session in the top five for 50 of 53 questions.
`session-wide-75` tied for the highest all@10, at 51 of 53, and had the
highest nDCG@10. Excluding shared sessions reduces the available
calibration histories, so the calibration score has limited power to
distinguish configurations.

### LoCoMo calibration

| Profile | Scored | Fractional turn recall@5 | Fractional turn recall@25 | Turn all@5 | Turn nDCG@10 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original contextual reranker (`context-rerank`) | 233 | 74.23% | 81.90% | 69.96% | 64.09% |
| Depth 48 (`turn-deep`) | 233 | 74.77% | 83.25% | 70.39% | 63.93% |
| Depth 48, 75% reranker (`turn-deep-75`) | 233 | 74.74% | 82.93% | 70.39% | 65.35% |
| Temperature-scaled logits (`turn-logit`) | 233 | 74.74% | 84.01% | 70.39% | 64.26% |
| Turn and context blend (`turn-anchored`) | 233 | 76.22% | 83.79% | 72.53% | 66.71% |

`turn-anchored` is the sole new LoCoMo test profile. It mixes the
standalone turn's cross-encoder score (55%) and contextual score (45%),
then weights the mixture at 65% against the initial hybrid score. Its
calibration fractional turn recall@5 led the baseline by 1.99 points.

## Published references

The retrieval columns score evidence against gold source IDs. The task
columns score answers or actions after memory retrieval. Every source below
was accessed on **2026-12-09**. Percentages across different units, depths,
datasets, readers, or judges describe different experiments.

| Dataset and license | Published retrieval | Published task result and leaderboard |
| --- | --- | --- |
| LongMemEval-S cleaned, MIT | Grove reported **99.36% any@5** and **96.17% all@5** across 470 questions using the official session scorer. Attemory v0.1.3 reported **96.38% all@5** with its 9B tier. Recallium reported **99.8% any@5**, **98.3% fractional recall@5**, and **96.0% all@5** in a table labeled 500 questions. | Recallium reported **98.4%** QA with its agentic reader and **90.2%** with the official GPT-4o reader over the same retrieved pages. Renor also reports **98.4%** judged QA in a single run over the public set. Vectorize's published AMB table shows Hindsight at **94.6%** QA. [Dataset and MIT license](https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned), [official paper, March 2025 revision](https://arxiv.org/abs/2410.10813), [Grove, Oct 22 2026 revision](https://x-arc.ai/releases/grove/benchmark/grove-longmemeval-xarc.pdf?v=20261022), [Attemory, Aug 13 2026 receipt](https://github.com/AttemorySystem/attemory/blob/2079107965a88067133b5fb6513712581fbaa45c/benchmarks/LongMemEval.md), [Recallium, Sep 30 2026 run](https://recallium.ai/benchmarks), [Renor, Oct 27 2026 run](https://renor.cloud/research), [Hindsight AMB table](https://benchmarks.hindsight.ai/benchmarks) |
| LoCoMo-10, CC BY-NC 4.0 | ROXY reported **89.3% fractional recall@5 by session**. MemHouse reported **90.1% any@5** and **78.8% all@5 by session** over 1,536 questions. SuperLazy reports **79.3% fractional turn recall@5** and **84.3% at @10** on 1,536 questions. The Entity-Memory Graph paper reported **64.17% fractional recall@5** and **84.48% at @25** by turn. Engram reported **90.7% fractional turn recall** with a 100-memory budget. | Renor reported **96.7%** judged QA in one run on the public set. Entire Graph reported **94.74%** judged QA over 1,540 questions in its controlled comparison, and Engram reported **94.1%** on that question count. Supermemory reported **93.0%**, and Vectorize's published AMB table shows Hindsight at **92.0%**. The original paper evaluates generated answers with token F1. [Dataset and license](https://github.com/snap-research/locomo/blob/main/LICENSE.txt), [original paper, Aug 2024](https://aclanthology.org/2024.acl-long.747/), [ROXY paper, Table 1](https://openreview.net/pdf?id=edxkMD5v3I), [MemHouse, Nov 28 2026 run](https://memhouse.org/blog/longmemeval-locomo-benchmark-results/), [SuperLazy retrieval results](https://www.superlazy.in/research/retrieval-recall), [Entity-Memory Graph, Aug 28 2026](https://arxiv.org/abs/2608.27925), [Renor, Oct 28 2026 run](https://renor.cloud/research), [Entire Graph comparison](https://github.com/entireio/entire-graph/blob/main/bench/memory/LOCOMO-COMPARISON.md), [Engram receipt, Jul 18 2026](https://github.com/ahammadnafiz/engram/blob/7eb8a7855735bc66f11d5c655e3ebe8d5f1adfce/docs/benchmarks.md), [Supermemory, Nov 2026 runs](https://supermemory.ai/research/), [Hindsight AMB table](https://benchmarks.hindsight.ai/benchmarks) |
| LongMemEval-V2, Apache 2.0 | Official method returns compact multimodal trajectory context. The public ranking uses accuracy and memory-query latency. | The authors' AgentRunbook-C baseline is **74.9%** accuracy on Small and **70.1%** on Medium. Supermemory reports **84.0%** on Small. The official leaderboard validates submissions and ranks them by LAFS gain. No local measurement in this text retrieval evaluation. [Official project and leaderboard, May 2026 release](https://xiaowu0162.github.io/longmemeval-v2/), [dataset license](https://huggingface.co/datasets/xiaowu0162/longmemeval-v2), [Supermemory run](https://supermemory.ai/research/) |
| BEAM, CC BY-SA 4.0 data | The headline leaderboard measures downstream answers across history lengths. | Past.dev reports **90.65%** for the 1M-token split and **85.03%** for 10M, alongside separate runs with different readers. No local measurement in this text evidence evaluation. [Past.dev leaderboard, Oct 2 2026](https://past.dev/benchmarks/beam), [official project and data license](https://github.com/mohammadtavakoli78/BEAM) |
| LoCoMo-Conv, derived from LoCoMo | The paper scores conversational retrieval recall separately across dialog, implicit, counterfactual, and composed queries. | The response track uses judged quality. The underlying LoCoMo license is CC BY-NC 4.0. No local measurement because an explicit license for the new annotations could not be verified from the official repository and paper. [Paper, Sep 3 2026](https://arxiv.org/html/2609.03467v1), [official release and attribution](https://github.com/MiuLab/LoCoMo-Conv#license--attribution), [underlying license](https://github.com/snap-research/locomo/blob/main/LICENSE.txt) |
| LoCoMo-Plus, underlying LoCoMo CC BY-NC 4.0 | The benchmark scores whether answers respect remembered constraints. | Brain Memory 0.10.0 reports **58.4%** on the cognitive subset with its Sonnet reader and judge. No local measurement. The derivative data license is unchecked after searching the release, paper, and dataset title. [ACL paper, July 2026](https://aclanthology.org/2026.acl-long.1150/), [release](https://github.com/xjtuleeyf/Locomo-Plus), [Brain Memory, Dec 2026 report](https://brainmemory.ai/docs/benchmarks/locomo-plus/) |
| Memora, Apache 2.0 repository | The released tasks grade whether a system remembers, supersedes, or forgets state as requested. | The official evaluation reports judged answer quality by task and overall. No local measurement in this text evidence evaluation. [Paper, Apr 21 2026](https://arxiv.org/abs/2604.20006), [release and license](https://github.com/geniesinc/Memora) |
| DolphinBench, Apache 2.0 | Measures completion of tool-using tasks dependent on earlier conversations. The official ranking includes accuracy, cost, and latency. | Supermemory reports **83.0%** task accuracy. No local measurement in this evidence evaluation. [Dataset license](https://huggingface.co/datasets/mem0ai/dolphinbench), [official project and leaderboard, Sep 21 2026 paper](https://dolphinbench.ai/), [Supermemory run](https://supermemory.ai/research/) |
| PrecisionMemBench, MIT | Tenure reported **100% mean precision and recall** over 43 active single-turn cases and **12/12** session assertions. | Gold and prohibited belief IDs provide a direct retrieval score. No local measurement of the belief lifecycle and isolation tests. [Official repository, Sep 16 2026 Tenure run](https://github.com/tenurehq/precisionmembench) |
| Beyond Source Records, Dec 2026 | Uses diagnostic queries for deletion, invalidation, supersession, and isolation. | The preprint reports that Letta reduced behavioral violations by **2.1 points** on the Qwen arm and **0.3 points** on the Gemma arm versus Full History. No local measurement. Public dataset and license unchecked after searching the title, arXiv ID, and author for a release in general and literature searches. [Paper, Dec 4 2026](https://arxiv.org/abs/2612.06827) |

[Sources, licences and attribution of the data](DATA-NOTICE.md). LoCoMo data is used for local noncommercial benchmark research under its
published terms. The repository contains the adapter and aggregate results.

The December search included newly indexed work and primary leaderboard
pages. The Dec 7 MemRx preprint treats LoCoMo and LongMemEval as existing
datasets and routes between four memory views. It adds a method comparison
without establishing a new benchmark. [MemRx, Dec 7 2026](https://arxiv.org/abs/2612.10320)

Two December reports provide local or lexical reference points. ColdMemory
reported **96.6% any@5** and **86.0% all@5** on 470 LongMemEval questions
with stdlib retrieval in its Dec 4 run. Brain Memory 0.10.0 published
**97.8% all-evidence coverage** from a variable number of results averaging
13.5 sessions, and **93.4%** judged QA on 500 questions. [ColdStack, Dec 4
run](https://coldstack.dev/proof), [Brain Memory, Dec 2026
report](https://brainmemory.ai/docs/benchmarks/longmemeval/)

## Evaluation

Each LongMemEval query searches its own released history. Each LoCoMo query
searches only its assigned conversation. LongMemEval uses one anonymous note
per session, with passages bounded by dialogue turns. LoCoMo uses one note per
turn, including the release's image captions where supplied. The adapted text
contains speaker labels. Session timestamps are available to the new ranker.
The source maps used to score turn or session IDs stay outside the index.
LongMemEval-M is unmeasured because the pinned file is 2.74 GB and exceeds
the run's 1 GB scratch target. The oracle variant already contains only
evidence sessions. [Pinned dataset files, accessed 2026-12-09](https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/tree/98d7416c24c778c2fee6e6f3006e7a073259d48f), [official variant descriptions](https://github.com/xiaowu0162/LongMemEval#-dataset-format)

All metrics are macro-averaged over questions. Any@k credits one or more
relevant IDs. All@k requires every relevant ID. Fractional recall@k counts the
fraction of relevant IDs returned, and nDCG discounts relevant IDs by rank.
LoCoMo session scores first collapse hits to distinct sessions. LongMemEval
excludes the abstention IDs, and LoCoMo excludes adversarial questions and
questions with no evidence IDs. Unmatchable supplied IDs stay in the gold set.
Reported scores measure retrieval, including incomplete evidence sets.

The Python harness uses the production Markdown parser, SQLite FTS5 BM25,
BGE embeddings, and reciprocal rank fusion for the baseline arms. It uses
CPU inference. The dataset and model snapshots are pinned. Each held-out
configuration is reserved before retrieval and logged with aggregate scores.
[Splits and test protocol](SPLITS.md), [official LongMemEval retrieval scorer](https://github.com/xiaowu0162/LongMemEval/blob/main/src/retrieval/eval_utils.py), [BGE ONNX export, MIT](https://huggingface.co/Qdrant/bge-small-en-v1.5-onnx-Q), [MiniLM, Apache 2.0](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2)


## Development

On 233 LoCoMo development questions, BM25 scored 48.07% all@5 by turn,
baseline hybrid 59.66%, and MiniLM reranking 68.67%. The variant with
model-scored term removal and same-session neighboring turns reached 69.96%.
The context is used for reranking. Returned IDs still identify individual
turns. LongMemEval development BM25 scored 82.52% all@5 over 103 answerable
questions. These figures came from development runs before the held-out
configuration was fixed.

The alternative ranker fuses passage BM25 and dense similarity, keeps the
best spans per note, and gives a bounded bonus for matching names, dates,
and relative time expressions. The MiniLM cross encoder scores at most two
passages from each of 24 candidate notes. The LoCoMo variant also includes
the adjacent turns in cross-encoder input. Rust Potion uses the existing
native retrieval path and a separate cross-encoder arm.

## Held-out results

The [run ledger](bench/memory-test-runs.jsonl) records both calibrated runs as completed on December 10, 2026 UTC.

### LongMemEval-S

367 answerable questions were scored. The 22 abstention cases were excluded.

| Retrieval pipeline | Session any@5 | Session all@5 | Fractional session recall@5 | Session all@10 |
| --- | ---: | ---: | ---: | ---: |
| Python SQLite BM25 | 95.37% | 83.11% | 90.19% | 89.92% |
| Rust Potion hybrid | 97.28% | 88.83% | 93.80% | 95.10% |
| Rust Potion hybrid + MiniLM | 98.09% | 92.64% | 95.86% | 96.73% |
| Rust Potion hybrid + wider MiniLM reranking | 98.91% | 94.28% | 97.04% | 98.09% |
| gbrain A2, matched public receipt | 100.00% | 95.91% | 98.38% | — |

The wider configuration retrieved all gold sessions in the top five for 346 of
367 questions, up from 340. The matched gbrain receipt has 352 successes.
Brain closed half the gap, with a gain of 1.63 percentage points on the
unrounded rates. The gain came from two additional successes each on
multi-session, preference, and temporal questions. At rank 10 the wider
configuration had 360 successes.

| Pipeline | Fractional session recall@1 | @5 | @10 | nDCG@10 |
| --- | ---: | ---: | ---: | ---: |
| Rust Potion hybrid + MiniLM | 62.18% | 95.86% | 98.00% | 95.48% |
| Rust Potion hybrid + wider MiniLM reranking | 62.59% | 97.04% | 98.77% | 96.09% |

The Python BGE hybrid and BGE + MiniLM runs reached the four-hour CPU
cutoff at 22:42 MST. Both attempts are logged as interrupted and have no
complete scores. The Rust Potion hybrid and its reranker completed on the
full held-out split. [Held-out run ledger](bench/memory-test-runs.jsonl)

### LoCoMo-10

1,303 questions from eight held-out conversations were scored. The protocol
excluded 385 adversarial or evidence-free questions. Nine scored questions
had at least one unmatchable released turn ID.

| Retrieval pipeline | Turn any@5 | Turn all@5 | Fractional turn recall@5 | Fractional turn recall@25 | Session all@5 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Python SQLite BM25 | 52.26% | 42.21% | 46.47% | 64.20% | 73.83% |
| Python BGE hybrid | 63.16% | 50.35% | 55.89% | 75.82% | 77.82% |
| BGE + query trimming + contextual MiniLM | 72.29% | 58.40% | 64.80% | 73.87% | 80.05% |
| BGE + MiniLM turn and context blend | 75.90% | 61.93% | 68.45% | 79.41% | 81.12% |

The turn and context blend gained 3.65 percentage points of fractional
turn recall@5 and 5.54 points at rank 25 over the contextual ranker.
Multi-hop questions gained 3.87 points of fractional recall@5, from 36.73%
to 40.60%. SuperLazy's published 79.3% fractional turn recall@5 covers
1,536 questions from all ten conversations. [SuperLazy, accessed 2026-12-09](https://www.superlazy.in/research/retrieval-recall)

| Pipeline | Fractional turn recall@1 | @5 | @10 | nDCG@10 |
| --- | ---: | ---: | ---: | ---: |
| BGE + query trimming + contextual MiniLM | 38.13% | 64.80% | 70.65% | 57.34% |
| BGE + MiniLM turn and context blend | 43.36% | 68.45% | 74.80% | 61.95% |

### Cost of the calibrated profiles

Retrieval time includes encoding, reranking, and Rust CLI transport where
applicable. Index time sums work across histories. Wall time covers each
four-worker run on the test laptop, including setup. The runs overlapped on that
machine. Rust index sizes include SQLite and vector sidecars. LoCoMo's
sizes represent allocated SQLite pages in its in-memory index.

| Profile | Query median | Query p95 | Index time summed | Index median / largest | Wall time |
| --- | ---: | ---: | ---: | ---: | ---: |
| LongMemEval-S `session-wide-75` | 8,625 ms | 16,892 ms | 674.85 s | 2.67 / 2.79 MiB | 18m 23s |
| LoCoMo `turn-anchored` | 5,276 ms | 9,244 ms | 186.24 s | 1.60 / 1.68 MiB | 31m 59s |

### Test attempts

| Dataset | Prior completed | Prior interrupted | Calibrated completed | Total attempts |
| --- | ---: | ---: | ---: | ---: |
| LongMemEval-S | 3 | 2 | 1 | 6 |
| LoCoMo | 3 | 0 | 1 | 4 |

Each calibrated profile ran once on its frozen held-out split.
[All starts and terminal records](bench/memory-test-runs.jsonl)

## Matched LongMemEval reference

Re-aggregating gbrain's same-release A2 receipt on the 367 held-out,
answerable questions gives **100.00% any@5**, **98.38% fractional recall@5**,
and **95.91% all@5** (352 of 367). The published full-set report gives 451 of 470
questions all their evidence, 95.96%. A2 uses opaque session IDs, OpenAI embeddings
and a Voyage reranker. [Oct 4 2026 run](https://github.com/garrytan/gbrain-evals/blob/e06cc93e1beef0ca08c8b04fafd31718110eb0e2/docs/benchmarks/2026-10-04-longmemeval-opaque-followups.md), [receipt comparison script](bench/memory_reference.py)

## Archived local controls, December 6, 2026

The original acceptance run compared five local pipelines over common
questions in benchmark-only indexes. Its LongMemEval-S output can be
rescored on the 367 frozen test IDs. The rescorer checks that every gold
session ID agrees with the pinned release. The index time and disk columns
cover the original 500 histories. Query latency covers the matched
subset and uses the original warm in-process adapters. The newer Rust
pipeline invokes a CLI and runs local cross-encoder inference per query.
[Archived control rescorer](bench/memory_reference.py)

| Archived system | Session recall@1 | @5 | @10 | nDCG@10 | All@5 | Median / p95 ms | Index s | Index MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Production `brain.py` + Potion | 57.07% | 90.32% | 96.06% | 89.49% | 83.38% | 5.47 / 9.89 | 461.52 | 937.06 |
| BM25 | 58.12% | 91.48% | 95.73% | 90.56% | 83.92% | 1.19 / 2.87 | 27.43 | 445.92 |
| Dense Potion | 50.26% | 87.27% | 93.89% | 84.57% | 79.56% | 0.48 / 0.99 | 86.56 | 101.49 |
| MemPalace + Potion | 57.50% | 92.72% | 96.37% | 90.57% | 86.10% | 58.93 / 196.53 | 638.74 | 1,912.70 |
| txtai + Potion | 57.00% | 92.78% | 96.71% | 90.78% | 86.92% | 4.52 / 15.93 | 226.09 | 1,019.09 |

The archived LoCoMo control used 1,533 questions with resolvable evidence
and scored sessions. Its fractional session recall@5 was 82.04% for
production Brain, 82.69% for BM25, 64.64% for dense Potion, 82.15% for
MemPalace, and 82.41% for txtai. The new LoCoMo results use a different
question set and score individual turns. The archived six-question local
reader smoke test measured 16.67% best exact match on each benchmark.
This round measures retrieval only. [MemPalace 3.12.0, November 12 release](https://pypi.org/project/mempalace/3.12.0/), [txtai 9.15.0, November 23 release](https://pypi.org/project/txtai/9.15.0/)

These published answer results were recorded in the archived review on
December 6. They use system-specific readers, evidence budgets, and
judges. The named rates therefore answer a different question from the
local retrieval scores.

| System | LongMemEval answer accuracy | LoCoMo answer accuracy | Dated evidence |
| --- | ---: | ---: | --- |
| Supermemory | 94.0% | 93.0% | November 2026 cloud report, “93.0%”. [Report](https://supermemory.ai/research/) |
| Mem0 managed v3 | 94.8% | 92.5% | May 13, 2026 revision, “94.8% (474/500)”. [Pinned results](https://github.com/mem0ai/memory-benchmarks/blob/4b61c5d31b9c668a12b4f5e78064248a02c82d2b/README.md#mem0-platform) |
| Zep | 90.2% | 94.7% | May 31, 2026 guide and December 6 methods snapshot, “reasoning = medium”. [Dated guide](https://www.getzep.com/ai-agents/how-to-test-agent-memory/), [method and results](https://www.getzep.com/research/memory-benchmarks/) |
| Letta | 77.67% | 77.12% | December 4, 2026 OmniMemEval snapshot, “77.12” and “77.67”. [Pinned results](https://github.com/MemTensor/OmniMemEval/blob/f231d8c815a165b8be730cc11976e3c9b08710f2/docs/user_memory/results.md) |
| LangMem | 49.20% | 83.27% | February 28, 2026 LightMem revision, “49.20”. October 8, 2026 Engram run, “83.27%”. [LightMem table 2](https://arxiv.org/html/2510.18866v4), [Engram comparison](https://engram.tools/en/insights/ai-agent-memory-benchmarks) |

## Reproduce

Run from this repository with Python 3.12, `uv`, and a built Rust `brain`.
Use a fresh working directory for an independent reproduction.

```sh
scripts/reproduce-memory.sh "$WORK_DIRECTORY" --config bm25 --config recall
scripts/reproduce-memory.sh "$WORK_DIRECTORY" --benchmark longmemeval-s \
  --rust-bin rust/target/debug/brain --config session-wide-75
```

The LoCoMo profile `turn-anchored` and the other profiles built on the BGE
model left the code when `recall` replaced them. Run them from the release
that had them:

```sh
BEFORE="$WORK_DIRECTORY/before"
git worktree add "$BEFORE" 8c77d1c
"$BEFORE/scripts/reproduce-memory.sh" "$WORK_DIRECTORY/old" --benchmark locomo --config turn-anchored
```

```sh
scripts/reproduce-memory.sh /tmp/brain-memory-repro --headlines rust/target/debug/brain
```

This command measures LongMemEval-S SQLite BM25, Rust Potion hybrid and
its reranker, plus BM25 and `recall` on LoCoMo. Without `--headlines PATH` or
`--config`, the script scores BM25 and `recall` on both benchmarks. It downloads
the pinned public inputs and model weights and records its ledger in the
working directory. Use `--split dev` to score development configurations.
The earlier Python ranker can also be used from a prepared index via
`brain_cli.commands.find(settings, query, use_memory=True)`. It needs the `hybrid` and
`rerank` extras, one run of `python -m brain_cli.memory`, which downloads the
reranker, and `brain embed` on the index. [Pinned Rust model, MIT](https://huggingface.co/minishlab/potion-base-8M)

Set `ARCHIVED_RESULTS` to the `results` directory of the original
benchmark report to re-aggregate the archived local LongMemEval-S controls.

```sh
PYTHONPATH=src python3 bench/memory_reference.py "$WORK_DIRECTORY" \
  --local-results "$ARCHIVED_RESULTS"
```

Run `bash scripts/test-all.sh` for the Rust and Python suites. With the
pinned inputs in `WORK_DIRECTORY`, set `MEMORY_BENCHMARK_DATA="$WORK_DIRECTORY"`
to include both real-data split tests.

## Post-ready summary and chart

On frozen retrieval tests, Brain's LongMemEval-S all-evidence recall@5
rose from 92.64% to 94.28%, recovering six more complete evidence sets on
367 questions. On 1,303 held-out LoCoMo questions, fractional turn
recall@5 rose from 64.80% to 68.45% and recall@25 rose from 73.87% to
79.41%. Both runs used local CPU inference and calibration-only selection.

Use **Brain retrieval on frozen memory benchmarks** as the chart title.
Group bars by benchmark and measure, with percent on a 0–100 scale and
one series for each system. Label the SuperLazy bar with its published
question count and split. [Chart CSV](bench/memory-retrieval-chart.csv)

## December 21, 2026 reproduction

The rerun used the same held-out question ledger, model snapshots
and profiles as the previous results. Neither headline recall metric
regressed. See the [per-question metrics](bench/dolphin/recall.csv).
Each row identifies the question by a hash of its text and sorted gold
IDs. Average each metric over the named benchmark, including zeroes.

| Profile | Scored | Measure | Previous | Rerun |
| --- | ---: | --- | ---: | ---: |
| LongMemEval-S session-wide-75 | 367 | All gold sessions at 5 | 94.28% | 346/367 (94.28%) |
| LongMemEval-S session-wide-75 | 367 | Any gold session at 5 | 98.91% | 363/367 (98.91%) |
| LoCoMo turn-anchored | 1,303 | Fraction of evidence turns at 5 | 68.45% | 68.45% |
| LoCoMo turn-anchored | 1,303 | Fraction of evidence turns at 25 | 79.41% | 79.41% |

The reproduction used the two single-profile commands above with
`--receipts`, at commit `8c77d1c` with
[older-runs.patch](bench/dolphin/older-runs.patch) applied, which adds that option. It measured recall while other jobs ran. The individual
latencies include contention. The separate [registered
comparison](bench/dolphin/PROTOCOL.md) measures correct retrievals,
search time and tokens handed to an agent. Neither retrieval test asks
an agent to perform an action.

### Effective complete retrievals per 100

Brain had the highest observed combined retrieval score among the three
local configurations on these 367 questions. It also returned the most
complete top fives. SQLite had the lowest search latency. The registered
score is 100 times complete top fives divided by questions plus search
seconds divided by 30 plus returned tokens divided by 10,000.

| Local configuration | Effective | Complete at 5 | Search seconds | Returned tokens | Median ms | p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Brain session-wide-75 | 36.85 | 346 | 1,197.196 | 5,319,625 | 3,182.89 | 4,299.69 |
| SQLite FTS5 full sessions | 35.94 | 318 | 0.145 | 5,178,238 | 0.30 | 0.99 |
| gbrain PGLite keyword | 31.04 | 249 | 5.011 | 4,350,208 | 13.50 | 21.33 |

The gap to SQLite was 0.91 points. A post-hoc paired bootstrap gives a
95% interval of −0.24 to 2.15. This supports reporting the measured
ordering on this set. A lead on other questions is uncertain. The
interval against local gbrain was 3.94 to 7.72. The calculation resamples
367 questions with replacement 10,000 times using seed 1221. It keeps
each question's observed timings and tokens across all arms. It does
not model changing host load, repeated histories or alternative settings.

Brain's ranking includes a Rust subprocess and local neural models.
SQLite searches in-process. gbrain uses a persistent local process and
returned five sessions on 250 questions, with shorter lists on the rest.
These two keyword controls index whole sessions. The prior SQLite result
used passages. The published gbrain A2 result above used different models
and remains higher on unadjusted complete recall. No A2 resource score
is inferred. Each Brain outcome matched the independent rerun by hash.
[Per-question rankings and costs](bench/dolphin/retrieval.jsonl) ·
[Recompute with Python](bench/dolphin/retrieval_report.py) ·
[Raw totals](bench/dolphin/retrieval.csv)
