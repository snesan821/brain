# Agent-memory retrieval benchmarks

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

LoCoMo data is used for local noncommercial benchmark research under its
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

### LongMemEval-S

367 answerable questions were scored. The 22 abstention cases were excluded.

| Retrieval pipeline | Session any@5 | Session all@5 | Fractional session recall@5 | Session all@10 |
| --- | ---: | ---: | ---: | ---: |
| Python SQLite BM25 | 95.37% | 83.11% | 90.19% | 89.92% |
| Rust Potion hybrid | 97.28% | 88.83% | 93.80% | 95.10% |
| Rust Potion hybrid + MiniLM | 98.09% | 92.64% | 95.86% | 96.73% |
| gbrain A2, matched public receipt | 100.00% | 95.91% | 98.38% | — |

The local Rust hybrid with MiniLM gained 9.54 percentage points of all@5
over Python BM25. It closed the multi-session gap from 67.78% to 87.78% and
the temporal gap from 77.08% to 86.46%. Its all@5 was 3.27 points below the
matched gbrain receipt.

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

The contextual ranker gained 8.06 percentage points in turn all@5 over the
BGE baseline. Fractional recall@25 fell 1.95 points. Multi-hop questions
still had the lowest turn all@5, at 13.75%. SuperLazy's 79.3% fractional
turn recall@5 uses all ten conversations. The eight-conversation result
here does not establish a leaderboard rank. [SuperLazy, accessed 2026-12-09](https://www.superlazy.in/research/retrieval-recall), [held-out run ledger](bench/memory-test-runs.jsonl)

## Matched LongMemEval reference

Re-aggregating gbrain's same-release A2 receipt on the 367 held-out,
answerable questions gives **100.00% any@5**, **98.38% fractional recall@5**,
and **95.91% all@5**. The published full-set report gives 451 of 470
questions all their evidence. A2 uses opaque session IDs, OpenAI embeddings
and a Voyage reranker. [Oct 4 2026 run](https://github.com/garrytan/gbrain-evals/blob/e06cc93e1beef0ca08c8b04fafd31718110eb0e2/docs/benchmarks/2026-10-04-longmemeval-opaque-followups.md), [receipt comparison script](bench/memory_reference.py)

## Reproduce

Run from this repository with Python 3.12, `uv`, and a built Rust `brain`.
Use a fresh working directory for an independent reproduction.

```sh
scripts/reproduce-memory.sh /tmp/brain-memory-repro --headlines rust/target/debug/brain
```

This command measures LongMemEval-S SQLite BM25, Rust Potion hybrid and
its reranker, plus all three LoCoMo configurations. Omit `--headlines PATH`
to run the Python configurations on both benchmarks. The script downloads
the pinned public inputs and model weights and records its ledger in the
working directory. Use `--split dev` to score development configurations.
The Python ranker can also be used from a prepared index via
`brain_cli.commands.find(settings, query, use_memory=True)`. Run `brain embed`
against the index before calling that API. [Pinned Rust model, MIT](https://huggingface.co/minishlab/potion-base-8M)
