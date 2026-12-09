# Search benchmark checkpoint

December 8, 2026. The 522,931-passage Quora corpus, original seed-42 test
queries and qrels, and both recall datasets are available. The 512-query dev
calibration split and the 1,000-query test ledger were committed before tuning.

Calibration scored 0.818779 NDCG@10 for embedded BM25, 0.820712 with a 0.035
ordered bigram weight, and 0.854151 for normalized BM25 fused with Potion
cosine similarity at a 0.68 dense weight. No held-out retrieval or timing
had been run at this checkpoint.
