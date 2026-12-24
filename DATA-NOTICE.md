# Data used in the memory benchmarks

The scripts in `bench/` download these sets from their publishers at pinned versions. This repository stores none of
their text: no conversation, question, answer or rubric. It keeps question hashes, task numbers, scores, times and token
counts. The licences below cover the data, and Brain's own MIT licence does not replace them.

| Data | Authors | Licence | What we did with it |
| --- | --- | --- | --- |
| [BEAM](https://huggingface.co/datasets/Mohammadta/BEAM), [paper](https://arxiv.org/abs/2510.27246) | Mohammad Tavakoli, Alireza Salemi, Carrie Ye, Mohamed Abdalla, Hamed Zamani, J Ross Mitchell | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) | Split chats into messages, removed inline plan numbers, turned some questions into document tasks. The derived counts in `bench/dolphin/beam.jsonl` are under the same licence. |
| [LongMemEval, cleaned release](https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned), [paper](https://arxiv.org/abs/2410.10813) | Di Wu, Hongwei Wang, Wenhao Yu, Yuwei Zhang, Kai-Wei Chang, Dong Yu | [MIT](https://github.com/xiaowu0162/LongMemEval/blob/main/LICENSE), Copyright (c) 2024 Di Wu | Split sessions into messages, turned some questions into document tasks. |
| [LoCoMo](https://github.com/snap-research/locomo), [paper](https://arxiv.org/abs/2402.17753) | Adyasha Maharana, Dong-Ho Lee, Sergey Tulyakov, Mohit Bansal, Francesco Barbieri, Yuwei Fang | [CC BY-NC 4.0](https://github.com/snap-research/locomo/blob/main/LICENSE.txt) | Split conversations into messages with their image captions, turned some questions into document tasks. Research use only: the data may not be used commercially. |
| [DolphinBench](https://huggingface.co/datasets/mem0ai/dolphinbench), [paper](https://arxiv.org/abs/2609.24971) | Soumil Rathi, Deshraj Yadav, Taranjeet Singh (Mem0) | [Apache 2.0](https://github.com/mem0ai/dolphinbench/blob/main/LICENSE) | Ran its tasks, simulated apps, checks and judge prompts unchanged, with other models. The release has no NOTICE file. |

Anyone who rebuilds the converted tasks with `bench/dolphin/people.py` holds an adaptation of these sets and has to keep
their terms: credit for all, the same licence for tasks made from BEAM, and no commercial use for those made from LoCoMo.

Licences read on December 22, 2026.
