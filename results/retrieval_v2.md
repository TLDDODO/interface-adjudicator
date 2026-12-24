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
| `sentence-transformers/all-MiniLM-L6-v2` **(best dense)** | fastembed | 384 | 4 | 0.2500 | 0.0417 | 0.0417 | 0.2500 |
| `BAAI/bge-small-en-v1.5` | fastembed | 384 | 4 | 0.2083 | 0.0417 | 0.0417 | 0.2500 |
| `ncbi/MedCPT-Query-Encoder` | transformers | 768 | 4 | 0.1250 | 0.0417 | 0.0417 | 0.2500 |
| `NeuML/pubmedbert-base-embeddings` | transformers | 768 | 4 | 0.0417 | 0.0417 | 0.0417 | 0.0833 |
| `allenai/specter2_base` | transformers | 768 | 4 | 0.0417 | 0.0417 | 0.0417 | 0.0833 |

recall@5, same corpus and same labels for every row (`results/corpus_cache.json`, built 2026-12-24T20:21:19Z). The keyword column does not depend on the embedding model and is shown only to confirm the corpus really is identical across rows.
<!-- GENERATED:EMBEDDERS:END -->

**The domain models lost, and lost consistently.** Three biomedical or scientific encoders
all sit below both general-purpose models, and the two that tie for worst (0.0417) also drag
the end-to-end number down to 0.0833 — the only rows where reranking cannot recover. The
best dense arm on this corpus is a general 384-dimension model, `all-MiniLM-L6-v2`. That is
the opposite of what the round set out to find, and it is what the measurement says.

Two things to hold against that before reading it as a general claim:

- **The corpus is small**: 4 scorable cases, so each case moves the mean by 0.25 at a time.
  A gap of one passage is not a result.
- **The gold label is "this passage states a residue range"**, not "this passage is about the
  right protein pair". A domain encoder may well be better at the topical judgement and still
  lose here, because what is being retrieved is a passage carrying *numbers*. This is a
  measurement of the thing the pipeline actually needs, not of the models in general.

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

Build it: `python scripts/compare_embedders.py --corpus fulltext --build-corpus`
(about an hour cold; the HTTP cache makes a rebuild much faster). Statistics are committed in
[`results/corpus_fulltext_stats.json`](corpus_fulltext_stats.json); the 7.5 MB of passage
text itself is not committed, and is rebuilt by that command.

Chunking: **1600 characters with 320 overlap** for full text, against 700/140 for abstracts.
A 700-character window over a whole paper splits a Results paragraph across several passages.

| case | chunks (abs) | chunks (full) | median chars | residue spans in source | in chunks | none cut | relevant (abs) | relevant (full) |
|---|---|---|---|---|---|---|---|---|
| `fat10_mad2` | 3 | 175 | 1517 | 30 | 37 | True | 0 | 16 |
| `b2cl1_bak` | 15 | 46 | 1507 | 1 | 1 | True | 0 | 0 |
| `cdk2_ccna2` | 79 | 1569 | 1517 | 54 | 71 | True | 1 | 29 |
| `mdm2_p53` | 77 | 1447 | 1511 | 79 | 100 | True | 6 | 18 |
| `pcna_cdn1a` | 89 | 86 | 1516 | 51 | 66 | True | 6 | 2 |
| `rash_raf1` | 78 | 1491 | 1512 | 38 | 49 | True | 2 | 7 |

**The premise holds, and by a wide margin.** Across these cases the abstract corpus yields
**15** passages that state a residue range; the full-text corpus yields **72**, and
5 of 6 cases become scorable instead of 4. `none cut` is the chunking check: the count of
residue ranges found inside the chunks is at or above the count in the source text before
chunking, for every case, so no range was split in half. (It can be higher: the 320-character
overlap repeats some.)

Two things this table also shows, which matter for reading the recall numbers below:

- **Open-access coverage is uneven.** `b2cl1_bak` (46 chunks, 1 residue span) and
  `pcna_cdn1a` (86) got very little open-access full text, while `cdk2_ccna2`,
  `mdm2_p53` and `rash_raf1` got over 1400 chunks each. The corpus is not uniformly deeper -
  it is much deeper for some pairs and barely changed for others.
- **recall@5 is now scored against a far larger denominator.** With 29 relevant passages in a
  case, recall@5 cannot exceed 5/29 = 0.17 however good the retriever is. The full-text
  recall@5 figures below are therefore **not comparable with the abstract ones as raw
  numbers**, and each is reported with the ceiling its case count allows.



## 4. Final configuration and why

_pending — written once sections 2 and 3 have their numbers._
