# Agent-memory retrieval benchmarks

## Published references

The retrieval columns score evidence against gold source IDs. The task
columns score answers or actions after memory retrieval. Every source below
was accessed on **2026-12-09**. Percentages across different units, depths,
datasets, readers, or judges describe different experiments.

| Dataset and license | Published retrieval | Published task result and leaderboard |
| --- | --- | --- |
| LongMemEval-S cleaned, MIT | Grove reported **99.36% any@5** and **96.17% all@5** across 470 questions using the official session scorer. Attemory v0.1.3 reported **96.38% all@5** with its 9B tier. Recallium reported **99.8% any@5**, **98.3% fractional recall@5**, and **96.0% all@5** in a table labeled 500 questions. | Recallium reported **98.4%** QA with its agentic reader and **90.2%** with the official GPT-4o reader over the same retrieved pages. Vectorize's published AMB table shows Hindsight at **94.6%** QA. [Dataset and MIT license](https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned), [official paper, March 2025 revision](https://arxiv.org/abs/2410.10813), [Grove, Oct 22 2026 revision](https://x-arc.ai/releases/grove/benchmark/grove-longmemeval-xarc.pdf?v=20261022), [Attemory, Aug 13 2026 receipt](https://github.com/AttemorySystem/attemory/blob/2079107965a88067133b5fb6513712581fbaa45c/benchmarks/LongMemEval.md), [Recallium, Sep 30 2026 run](https://recallium.ai/benchmarks), [Hindsight AMB table](https://benchmarks.hindsight.ai/benchmarks) |
| LoCoMo-10, CC BY-NC 4.0 | ROXY reported **89.3% fractional recall@5 by session**. MemHouse reported **90.1% any@5** and **78.8% all@5 by session** over 1,536 questions. The Entity-Memory Graph paper reported **64.17% fractional recall@5** and **84.48% at @25** by turn. Engram reported **90.7% fractional turn recall** with a 100-memory budget. | Entire Graph reported **94.74%** judged QA over 1,540 questions in its controlled comparison, and Engram reported **94.1%** on that question count. Supermemory reported **93.0%**, and Vectorize's published AMB table shows Hindsight at **92.0%**. The original paper evaluates generated answers with token F1. [Dataset and license](https://github.com/snap-research/locomo/blob/main/LICENSE.txt), [original paper, Aug 2024](https://aclanthology.org/2024.acl-long.747/), [ROXY paper, Table 1](https://openreview.net/pdf?id=edxkMD5v3I), [MemHouse, Nov 28 2026 run](https://memhouse.org/blog/longmemeval-locomo-benchmark-results/), [Entity-Memory Graph, Aug 28 2026](https://arxiv.org/abs/2608.27925), [Entire Graph comparison](https://github.com/entireio/entire-graph/blob/main/bench/memory/LOCOMO-COMPARISON.md), [Engram receipt, Jul 18 2026](https://github.com/ahammadnafiz/engram/blob/7eb8a7855735bc66f11d5c655e3ebe8d5f1adfce/docs/benchmarks.md), [Supermemory, Nov 2026 runs](https://supermemory.ai/research/), [Hindsight AMB table](https://benchmarks.hindsight.ai/benchmarks) |
| LongMemEval-V2, Apache 2.0 | Official method returns compact multimodal trajectory context. The public ranking uses accuracy and memory-query latency. | The authors' AgentRunbook-C baseline is **74.9%** accuracy on Small and **70.1%** on Medium. Supermemory reports **84.0%** on Small. The official leaderboard validates submissions and ranks them by LAFS gain. No local measurement in this text retrieval evaluation. [Official project and leaderboard, May 2026 release](https://xiaowu0162.github.io/longmemeval-v2/), [dataset license](https://huggingface.co/datasets/xiaowu0162/longmemeval-v2), [Supermemory run](https://supermemory.ai/research/) |
| BEAM, CC BY-SA 4.0 data | The headline leaderboard measures downstream answers across history lengths. | Past.dev reports **90.65%** for the 1M-token split and **85.03%** for 10M, alongside separate runs with different readers. No local measurement in this text evidence evaluation. [Past.dev leaderboard, Oct 2 2026](https://past.dev/benchmarks/beam), [official project and data license](https://github.com/mohammadtavakoli78/BEAM) |
| LoCoMo-Conv, derived from LoCoMo | The paper scores conversational retrieval recall separately across dialog, implicit, counterfactual, and composed queries. | The response track uses judged quality. The underlying LoCoMo license is CC BY-NC 4.0. No local measurement because an explicit license for the new annotations could not be verified from the official repository and paper. [Paper, Sep 3 2026](https://arxiv.org/html/2609.03467v1), [official release and attribution](https://github.com/MiuLab/LoCoMo-Conv#license--attribution), [underlying license](https://github.com/snap-research/locomo/blob/main/LICENSE.txt) |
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

## Evaluation

Each LongMemEval query searches its own released history. Each LoCoMo query
searches only its assigned conversation. LongMemEval uses one anonymous note
per session, with passages bounded by dialogue turns. LoCoMo uses one note per
turn, including the release's image captions where supplied. The adapted text
contains speaker labels. Session timestamps are available to the new ranker.
The source maps used to score turn or session IDs stay outside the index.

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
