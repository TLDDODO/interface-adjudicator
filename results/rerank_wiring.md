# Is the cross-encoder rerank wired in? — code trace, no changes

Asked: find the actual call path in the code, not the documentation; report whether the stage
is missing or wired-but-bypassed. **Neither. It is wired, and it runs.** The measurements below
say what is actually holding dense recall at 0.25.

## 1. The call path, in code

| step | where | what it does |
|---|---|---|
| model load | `agent/rag.py:450` `_reranker()` | `fastembed.rerank.cross_encoder.TextCrossEncoder(RERANK_MODEL)`, cached in `_MODELS` |
| model name | `agent/rag.py:53` | `RERANK_MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"` — a local cross-encoder, no LLM call |
| scoring | `agent/rag.py:457` `rerank()` | scores every candidate against the query, sorts descending, returns the top `k` |
| switch | `agent/rag.py:90` | `use_rerank` defaults to `_flag("RAG_RERANK", True)` — **on** unless the environment turns it off |
| call site | `agent/rag.py:669` inside `retrieve()` | `reranked = rerank(question, candidates, config.top_k)` |
| consumer | `agent/rag.py:674` | `top = [c for c, _ in reranked] if reranked else candidates[:config.top_k]` |
| production path | `agent/literature.py:279` | `rag.answer_question(..., rag.RagConfig())` — the default config, so rerank is on |

It is not bypassed. The only paths that skip it are the two it should skip on, and both record
why in `notes`: `fastembed` not installed, or the call raising (then the fused order is kept).
In this environment `rag.available()` is `{'fastembed': True, 'faiss': True}`, so neither
applies.

**It demonstrably ran in the published measurement.** `results/rag_metrics.md` reports
"top-k changed by rerank" as **5/6** for the `full` configuration and 0/6 for `no_rerank`. A
stage that was not wired could not reorder five of six top-ks.

## 2. So why is recall 0.25? Measured, offline, from the cached corpus

`results/corpus_cache.json` holds every chunk and every relevance label, so the dense arm can be
ranked to full depth with no PubMed call and no LLM. Rank of each relevant passage in the dense
ranking, and recall at increasing depth:

| case | chunks | relevant | ranks of the relevant passages | r@5 | r@10 | r@20 | r@50 | r@100 |
|---|---|---|---|---|---|---|---|---|
| cdk2_ccna2 | 79 | 1 | 11 | 0.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| mdm2_p53 | 77 | 6 | 1, 4, 8, 26, 50, 51 | 0.333 | 0.500 | 0.500 | 0.833 | 1.000 |
| pcna_cdn1a | 89 | 6 | 1, 36, 38, 45, 47, 64 | 0.167 | 0.167 | 0.167 | 0.833 | 1.000 |
| rash_raf1 | 78 | 2 | 4, 9 | 0.500 | 1.000 | 1.000 | 1.000 | 1.000 |
| **mean** | | | | **0.250** | 0.417 | 0.667 | **0.916** | 1.000 |

`r@5 = 0.250` reproduces the 0.25 in `results/rag_metrics.md` exactly, which is what makes the
rest of the column trustworthy.

Three things follow, and they change what the fix has to be:

1. **The passages are retrievable.** They are not missing from the corpus and not unrankable —
   they sit at ranks 8 to 64. Depth 50 holds 91.6% of them.
2. **The candidate pool is the binding constraint.** `candidates` defaults to **20**
   (`agent/rag.py:96`), so the reranker is handed a pool containing `r@20` = **0.667** of the
   relevant passages. Everything at rank 21+ — which is where 4 of pcna_cdn1a's 6 and 3 of
   mdm2_p53's 6 live — is invisible to it before it starts.
3. **Inside that pool, the reranker is currently adding nothing.** It is handed 0.667 and
   returns a top-5 scoring **0.25** — identical to the dense top-5 it replaced, while changing
   the order 5 times out of 6. It is reordering, not promoting.

## 3. Two limits worth stating before any number is quoted as an improvement

- **A top-5 cannot hold six relevant passages.** mdm2_p53 and pcna_cdn1a have 6 each, so their
  recall@5 is capped at 5/6. The ceiling for mean recall@5 on this set is **0.917**, not 1.0.
- **Two of the six cases have zero relevant passages** in their corpus — fat10_mad2 (3 chunks,
  0) and b2cl1_bak (15 chunks, 0). Recall is undefined for them and they are excluded, which is
  the "4/6 questions scored" in the metrics table. No retrieval change can affect those two;
  only a different corpus could.

## 4. One finding outside what was asked

In the `full` configuration the **fusion makes things worse**: `results/rag_metrics.md` reports
recall@k of 0.25 for the vector arm, 0.04 for keyword, and **0.04 for the fused list** — fusing
a 0.25 arm with a 0.04 arm yields 0.04, below either sensible reading of "combine two arms".
The `vector_only` row keeps 0.25 fused. This is reported, not fixed: it was not in scope.

Reproduce: `python scripts/measure_retrieval_depth.py` (added in the next step).
