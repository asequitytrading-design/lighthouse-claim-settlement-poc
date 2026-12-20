# 2026-11-27 (vector search explorer)

- Notebook 03 section 4: chunking/indexing explained at the top, 15 synthetic sample queries,
  five retrieval strategies (`platform/retrieval.py`), comparison and recommendation. Live run on
  the dev prefix: all hit@3 = 1.0; MRR dense 0.956, hybrid 0.911, filtered_hybrid 0.956,
  parent_document 0.911, llm_rerank 1.000 (~2.4 s/query). Built-in reranker not enabled on
  Free Edition. Strategy choice for the assistant is a proposal awaiting the user.
- Unattributed gateway usage explained: 49 untagged calls, all by the user's identity, made before
  request tagging existed (2026-11-25 eval/judge runs; 2026-11-27 Claude's model probes).
  Applications (eval, try, agent) still do not tag calls: next platform phase.
