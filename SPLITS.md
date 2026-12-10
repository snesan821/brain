# BEIR Quora evaluation splits

The corpus has 522,931 passages. Use the original BEIR data directory,
including `q1000.json` and `quora/`. Input SHA-256 checksums are in
[`bench/quora_splits.py`](bench/quora_splits.py). Keep datasets and query text
outside git.

| Split | Queries | Selection |
| --- | ---: | --- |
| Calibration | 512 | Positive dev qrels, excluding held-out IDs and normalized texts. Sort IDs numerically, shuffle with Python `random.Random(43)`, take the first 512. |
| Held-out | 1,000 | Positive test qrels. Sort IDs numerically, shuffle with Python `random.Random(42)`, take the first 1,000. Verify exact equality with the original `q1000.json`. |

The [committed ledger](bench/quora-splits.json) pins ordered IDs and SHA-256
fingerprints of query text after Unicode NFKC normalization, case folding,
and tokenization into letter and number runs. The guard checks both ID and
text overlap. The calibration runner reads only calibration queries for
retrieval and scoring. Use calibration alone for choosing index parameters,
analyzers, candidate counts, and fusion weights. Freeze configurations before
held-out evaluation. Do not cache completed query rankings.

Follow the original latency harness. In a single warm process, execute one
warm-up pass over all 1,000 queries and score that pass once, removing query
self-matches before calculating NDCG@10 and Recall@10. Then time three
serial passes in the original query order with the same nearest-rank selection
as the original harness (rounded zero-based percentile index). Time the
retrieval call, including query encoding in hybrid mode, and exclude one-time
index loading and quality scoring. Record all three Linux load averages at the
start and end of each pass. Run only with five-minute load below 8 and without
another timing job. Report the median across the three runs for each percentile.

# Agent-memory retrieval splits

Use the pinned LongMemEval-S cleaned release and original LoCoMo-10 release.
The URLs and input SHA-256 digests are in
[`bench/memory_splits.py`](bench/memory_splits.py). Keep the dataset files,
questions, retrieved transcripts, and model weights outside git. The
[split ledger](bench/memory-splits.json) pins the original ordered question
fingerprints and the isolated calibration questions and their histories.

| Dataset | Calibration, scored | Test, scored | Split rule |
| --- | --- | --- | --- |
| LongMemEval-S cleaned | 53 of 56 questions | 367 of 389 questions | Preserve the original split by grouping questions sharing normalized text, a gold session ID, or an exact gold transcript. Use SHA-256 of the JSON pair `["brain-memory-v1", smallest_question_id]` modulo 5. Bucket 0 supplies calibration candidates. |
| LoCoMo-10 | 233 questions from conversations 30 and 41 | 1,303 questions from the remaining eight conversations | Sort whole conversations by SHA-256 of `brain-memory-v1:` followed by their release ID. Use the first two conversations for calibration. |

Reserve every test question and every session in its original history,
including distractors and abstention histories. Remove matching LongMemEval
sessions from calibration by release ID or by the hash of their ordered
speaker and whitespace-normalized turn text. Drop the entire calibration
question if its full gold set no longer survives. This reduces the original
111 calibration candidates to 56 and leaves all 389 test histories intact.
LoCoMo session IDs are scoped to their conversation, and the transcript hash
also catches duplicate material under another ID.

The loader verifies the input bytes and ordered memberships. It rejects
duplicate question IDs and calibration overlap by ID or normalized question
text (NFKC, case folding, letter and number runs), session ID, or transcript.
It also checks for held-out question text within individual calibration turns.
The same guard covers prompt examples and any additional tuning rows. The
runner accepts no such additional inputs. Its prompt prefix is a constant
instruction with no examples. The loader also scans string literals in the
benchmark and memory ranker for held-out question and session IDs and
normalized text. Only use the returned `--split dev` rows for retrieval
calibration. Set `MEMORY_BENCHMARK_DATA` to the pinned input directory to
exercise the real-data checks with pytest.

Every LongMemEval question gets its own index. LoCoMo indexes one whole
conversation at a time. Titles and file IDs are anonymous. Answer strings,
evidence selectors, answer markers and question types stay outside retrieval
inputs. Scoring joins ground truth after retrieval.

Freeze code and configurations before running held-out queries. A persistent
JSONL ledger records one started event before the first held-out query in each
configuration and one terminal event if the run completes or reports an error.
An interrupted run consumes its test attempt. Keep the original ledger for
subsequent runs of the same experiment: copy the committed ledger into the
working directory as `test-runs.jsonl` before scoring, then commit the added
events. A source edit or a rebuild does not reset a configuration's attempt.
An independent reproduction needs its own directory and ledger. Report
aggregate results without question texts or transcripts.

The default held-out configurations are BM25, Python BGE hybrid, and the
MiniLM reranker. LongMemEval uses the reranker on isolated passages. LoCoMo
uses the development-selected variant with embedded query trimming and
neighboring turns from the same session. The Rust Potion hybrid and its
reranker can be measured as additional predeclared configurations.
