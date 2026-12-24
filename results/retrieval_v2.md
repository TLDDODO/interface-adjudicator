# Retrieval v2 — embedding model and corpus

Built up one measurement at a time; each row below was committed as it was produced, so an
interrupted run never loses or repeats a measurement. Reproduce any single row with the
command next to it.

## 1. What the pipeline used before this round

| property | value | how it was read |
|---|---|---|
| embedding model | `BAAI/bge-small-en-v1.5` | `agent/rag.py`, `RagConfig.embed_model` |
| vector dimension | 384 | `rag.embed(["..."]).shape` |
| normalisation | L2, norm = 1.0 | `rag.embed` divides by the norm |
| similarity | cosine, via `faiss.IndexFlatIP` over normalised vectors | `agent/rag.py`, `VectorStore.__init__` |
| query handling | asymmetric: queries behind `"Represent this sentence for searching relevant passages: "`, passages bare | `agent/rag.py`, `QUERY_PREFIX` |

It is a **general-domain** model. That is the thing this round tests.

## 2. Embedding models compared

Reproduce a row: `python scripts/compare_embedders.py --model <name>`
Rebuild the table: `python scripts/compare_embedders.py --render`

<!-- GENERATED:EMBEDDERS:START -->
| embedding model | backend | dim | cases | vector | keyword | fused | final |
|---|---|---|---|---|---|---|---|
| `BAAI/bge-small-en-v1.5` **(best dense)** | fastembed | 384 | 4 | 0.2083 | 0.0417 | 0.0417 | 0.2500 |
| `ncbi/MedCPT-Query-Encoder` | transformers | 768 | 4 | 0.1250 | 0.0417 | 0.0417 | 0.2500 |
| `NeuML/pubmedbert-base-embeddings` | transformers | 768 | 4 | 0.0417 | 0.0417 | 0.0417 | 0.0833 |
| `allenai/specter2_base` | transformers | 768 | 4 | 0.0417 | 0.0417 | 0.0417 | 0.0833 |

recall@5, same corpus and same labels for every row (`results/corpus_cache.json`, built 2026-12-24T20:21:19Z). The keyword column does not depend on the embedding model and is shown only to confirm the corpus really is identical across rows.
<!-- GENERATED:EMBEDDERS:END -->

### Which candidates are actually reachable

The previous round reported that no biomedical model could be used, on the grounds that
fastembed ships none. **That was too quick a conclusion and this round withdraws it**: the
models need `torch` and `transformers`, both of which install from PyPI in this environment
(`download.pytorch.org` is blocked, plain PyPI is not). `agent/rag.py` gained a small
transformers backend beside the fastembed one, with the pooling each model's card specifies —
CLS for MedCPT and SPECTER2, mean for the PubMedBERT sentence model. MedCPT is a two-tower
model, so queries and articles go through its two different encoders; using one for both
would be the same class of error as dropping bge's query prefix.

## 3. Corpus: abstracts against full text

_pending — not yet measured._

## 4. Final configuration and why

_pending — written once sections 2 and 3 have their numbers._
