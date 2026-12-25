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
| embedding model | corpus | sections | dim | cases | labels | ceiling | vector | vector / ceiling | keyword | fused | final |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `sentence-transformers/all-MiniLM-L6-v2` **(best on this corpus)** | abstract | none | 384 | 4 | 15 | 0.9167 | 0.2500 | 0.2727 | 0.0417 | 0.0417 | 0.2500 |
| `BAAI/bge-small-en-v1.5` | abstract | none | 384 | 4 | 15 | 0.9167 | 0.2083 | 0.2272 | 0.0417 | 0.0417 | 0.2500 |
| `ncbi/MedCPT-Query-Encoder` | abstract | none | 768 | 4 | 15 | 0.9167 | 0.1250 | 0.1364 | 0.0417 | 0.0417 | 0.2500 |
| `NeuML/pubmedbert-base-embeddings` | abstract | none | 768 | 4 | 15 | 0.9167 | 0.0417 | 0.0455 | 0.0417 | 0.0417 | 0.0833 |
| `allenai/specter2_base` | abstract | none | 768 | 4 | 15 | 0.9167 | 0.0417 | 0.0455 | 0.0417 | 0.0417 | 0.2083 |
| `sentence-transformers/all-MiniLM-L6-v2` **(best on this corpus)** | fulltext | none | 384 | 5 | 55 | 0.5625 | 0.0725 | 0.1289 | 0.0658 | 0.0658 | 0.0625 |
| `BAAI/bge-small-en-v1.5` | fulltext | none | 384 | 5 | 72 | 0.4954 | 0.0555 | 0.1120 | 0.0499 | 0.0555 | 0.0624 |
| `sentence-transformers/all-MiniLM-L6-v2` **(best on this corpus)** | fulltext | results_methods | 384 | 5 | 55 | 0.5625 | 0.0433 | 0.0770 | 0.0533 | 0.0700 | 0.0267 |
| `sentence-transformers/all-MiniLM-L6-v2` **(best on this corpus)** | fulltext | weighted | 384 | 5 | 55 | 0.5625 | 0.0433 | 0.0770 | 0.0658 | 0.0800 | 0.0458 |

recall@5. Within one corpus every row sees identical passages and identical labels; the keyword column does not depend on the embedding model and is shown to confirm that. **Rows from different corpora are not comparable as raw recall**: `ceiling` is the highest recall@5 that corpus's label counts allow, and `vector / ceiling` is the share of it the dense arm reached, which is the column to compare across corpora.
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

### Wiring was checked before any of these numbers were believed

Every model above passed a self-retrieval health check first: take a passage out of the
corpus, use it verbatim as the query, and require the index to return that same passage at
rank 1. A model that fails that is wired wrong, and its recall number says nothing about the
model. Run it with `python scripts/health_check_retrieval.py`; the report is
[`results/retrieval_health.json`](retrieval_health.json).

All five passed 8 of 8 probes. The informative one is MedCPT: its query and document sides
are **different encoders**, so the same text takes two different paths and still lands at
rank 1 — that is evidence the two towers are compatible, not an artefact of matching a string
against itself.

**One model was genuinely misconfigured, and it was found this way.** `allenai/specter2_base`
was being used *without its proximity adapter*, which the model card requires: the base
encoder alone is a SciBERT-family model, not SPECTER2. With the adapter loaded **and
activated in the forward pass** — `load_adapter(set_active=True)` leaves it loaded but
inactive, which the library only warns about — the vectors change (cosine 0.95 against the
unadapted ones, measured, not assumed). The corrected measurement is in the table: dense
recall@5 is **unchanged at 0.0417**, but end to end it rises from 0.0833 to 0.2083. The
earlier SPECTER2 row was void and has been replaced, not kept alongside.

The other two domain models were checked against their cards and are correctly used:
`ncbi/MedCPT-Query-Encoder` is driven as the two-tower model it is (query encoder for
queries, `MedCPT-Article-Encoder` for passages, pinned by a test), and
`NeuML/pubmedbert-base-embeddings` is a genuine sentence-vector model, not a raw masked-LM
checkpoint — `library_name: sentence-transformers`, `pipeline_tag: sentence-similarity`, and
its `1_Pooling/config.json` specifies `pooling_mode_mean_tokens: true`, which is the pooling
used here. So its 0.0417 stands as a measurement of that model, correctly used.

The embedding cache key covers the adapter, the pooling and the document-side tower, not just
the model name — two configurations of one name are two different encoders, and a key on the
name alone would serve one's vectors for the other.

### Which candidates are actually reachable

The previous round reported that no biomedical model could be used, on the grounds that
fastembed ships none. **That was too quick a conclusion and this round withdraws it**: the
models need `torch` and `transformers`, both of which install from PyPI in this environment
(`download.pytorch.org` is blocked, plain PyPI is not). `agent/rag.py` gained a small
transformers backend beside the fastembed one, with the pooling each model's card specifies —
CLS for MedCPT and SPECTER2, mean for the PubMedBERT sentence model. MedCPT is a two-tower
model, so queries and articles go through its two different encoders; using one for both
would be the same class of error as dropping bge's query prefix.

## 2b. The cross-encoder: checked for a sign error, and there is not one

The suspicion was reasonable — a reranker that lowers recall is usually a wiring bug — so all
three candidate bugs were checked rather than reasoned about. None is present:

| what could be wrong | what the code does | pinned by |
|---|---|---|
| scores sorted ascending, so the worst candidate lands at rank 1 | `sorted(..., key=lambda x: -score)`, descending, and correct for negative logits too | `tests/test_a2_rerank.py::test_the_highest_scoring_candidate_comes_first`, `::test_negative_scores_are_ordered_the_same_way` |
| pair given as (document, query) | `rerank(query, [documents])`, query first, asserted on the recorded call | `::test_the_query_is_passed_as_the_query_and_documents_as_documents` |
| a bi-encoder used as a reranker | `fastembed.rerank.cross_encoder.TextCrossEncoder` with `Xenova/ms-marco-MiniLM-L-6-v2` | `::test_the_configured_model_is_a_cross_encoder_reranker` |

And it demonstrably does its job. On `mdm2_p53`, printed candidates and scores:

```
BEFORE rerank (fused top-5)        AFTER rerank (top-5, cross-encoder score)
 1. 10781812#1                      1. 16159876#0   +8.0925  GOLD
 2. 10781812#2                      2. 32337406#3   +6.5558
 3. 10781812#0                      3. 10781812#0   +6.3039
 4. 16159876#0   GOLD               4. 10781812#1   +6.3002
 5. 32337406#3                      5. 10781812#2   +5.7133
```

The passage that states the interface goes from rank 4 to rank 1, with the highest score. A
live test pins the same behaviour on a constructed example.

**So what was the earlier 0.75 to 0.25?** Not a sign error — the corpus. The attribution table
in [`results/retrieval_diagnosis.md`](retrieval_diagnosis.md) measured it: on the corpus that
figure came from, reranking lowered recall under *every* labelling rule, including the loose
one. That corpus's "relevant" passages were things like a percentage (`45-50% of CRC`) and
another protein's residues, which a cross-encoder reading the actual question correctly ranks
*down*. The reranker was penalised for being right about junk labels. On the corrected corpus
it is worth +0.21 (0.0417 fused to 0.2500 after reranking).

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



### What the full-text corpus did to recall

| corpus | passages stating a residue range | recall@5 ceiling | best dense recall@5 | share of ceiling reached |
|---|---|---|---|---|
| abstracts | 15 over 4 scorable cases | 0.9167 | 0.2500 | **0.2727** |
| full text | 72 over 5 scorable cases | 0.4954 | 0.0624 | **0.1260** |

**The premise was right and the fix did not pay off.** Abstracts really do mostly lack
interface residue numbers — full text multiplies the passages that state one by nearly five.
But the retriever finds a *smaller share* of them: the share of achievable recall@5 roughly
halves, 0.27 to 0.13. The reason is in the chunk counts in the table above: the haystack grew
about fiftyfold (46 to 1569 chunks for the deepest case) while the needles grew fivefold. More
of the answer is in the corpus and less of it reaches the top five.

This is reported as a negative result. It is not evidence that full text is useless — it is
evidence that **dropping a whole paper into the same flat index is the wrong way to use it**.
What would plausibly fix it (section-aware retrieval that looks in Results and Methods first,
or a two-stage search that finds the paper and then the paragraph) is not in this round's
scope: the round was allowed to change the model and the data source, not to add a retrieval
stage.

## 3b. What is actually in the full-text index, and whether sections help

### The index is mostly introduction

Section labels come from the JATS structure (`agent/literature.py:split_sections`), with a
subsection inheriting its parent — without that, 23 of one paper's 29 parts classified as
"other" and none of this would mean anything. Across the 6 cases, **5,353 chunks**:

| section | share of the index | relevant passages | share of the relevant ones |
|---|---|---|---|
| introduction | **40.1%** | 18 | **32.7%** |
| methods | 18.0% | 9 | 16.4% |
| discussion | 14.2% | 9 | 16.4% |
| results | 12.8% | 16 | 29.1% |
| other | 9.8% | 3 | 5.5% |
| abstract | 5.1% | 0 | 0.0% |

Results *is* enriched — 12.8% of the index holds 29.1% of the answers, 2.3× — and introduction
is diluted, 40.1% of the index for 32.7% of the answers. So the premise behind prioritising
Results is directionally right.

### Removing the junk (A3)

Reference lists, figure and table captions, acknowledgements and affiliations are out of the
index. They are where page ranges, panel numbers and grant numbers live, and the residue
pattern cannot tell those from residue ranges. **It also removed 17 of the 72 "relevant"
labels** — those labels were junk matches, which is the point.

Because both the labels and the index changed, raw recall is not comparable across the two
builds; the share of the achievable ceiling is. **0.1260 → 0.1289.** That is a rounding error,
not an improvement. What the clean-up really bought is a higher ceiling (0.4954 → 0.5625,
fewer junk labels crowding the five slots) and labels that mean what they say. The retrieval
itself did not get better.

### Prioritising Results and Methods (A4) — it made retrieval worse

Same corpus, same labels, same model, same queries:

| configuration | vector recall@5 | share of ceiling | final (after rerank) |
|---|---|---|---|
| no section filter | **0.0725** | **0.1289** | **0.0625** |
| only Results + Methods + Abstract | 0.0433 | 0.0770 | 0.0267 |
| weighted toward Results and Methods | 0.0433 | 0.0770 | 0.0458 |

Both lose, and the cause is in the table above, not in the tuning: **the filter can reach only
25 of the 55 relevant passages — 45.5%.** Introduction alone holds 32.7% of them, more than
Results does. Papers restate a known interface in their introduction while citing the work that
established it, and that sentence is often the cleanest statement of it in the whole paper. The
weighted configuration lost for the same reason: down-weighting introduction to 0.8 demoted a
third of the answers.

**So section filtering is off by default, and so is full text.** Not because it could not be
made to work — because on this corpus, with these labels, it was measured and it lost.

A weighting fitted to the enrichment column above would score better. It is not in the code and
no number from it is reported: those weights would be read off the same cases they were then
scored on, which measures the fitting, not the retrieval.

### Full text against abstracts, after all of this

| corpus | labels | ceiling | vector | share of ceiling |
|---|---|---|---|---|
| abstracts | 15 | 0.9167 | **0.2500** | **0.2727** |
| full text, junk removed | 55 | 0.5625 | 0.0725 | 0.1289 |

Abstracts still win by more than 2× on the share of what is reachable. The full-text haystack
grew roughly 50× while the needles grew under 4×. **Full text stays off by default** — the same
conclusion as before the section work, now with the section hypothesis tested rather than
assumed.

*The `BAAI/bge-small-en-v1.5 [fulltext]` row in the table above was measured on the pre-A3
corpus (72 labels, ceiling 0.4954) and is not comparable with the 55-label rows; it was not
re-measured because it takes ~46 minutes and the default was already decided on the abstract
corpus, where both models were measured identically.*

## 4. Final configuration and why

| setting | value | why, with the number |
|---|---|---|
| embedding model | **`sentence-transformers/all-MiniLM-L6-v2`** (changed from `BAAI/bge-small-en-v1.5`) | higher dense recall@5 on **both** corpora (0.2500 vs 0.2083 on abstracts, 0.0624 vs 0.0555 on full text) and about 20x faster to embed the same passages (8.6 s vs 109.8 s on the abstract corpus; 120 s vs 2796 s on the full-text one). One corpus alone would not justify a switch of 0.0417 — one passage — but the direction is the same on two independent corpora and the speed difference is large and consistent. |
| biomedical embedding models | **not adopted** | MedCPT 0.1250, PubMedBERT 0.0417, SPECTER2 0.0417, all below both general models on the same corpus and labels. |
| query prefix | follows the model | the instruction prefix is bge's, and applies only to `BAAI/bge*`; MiniLM is symmetric, so the switch turns it off automatically. |
| literature corpus | **abstracts by default; Europe PMC full text available and off** | section 3b: with the junk sections removed, full text reaches 0.1289 of its achievable recall@5 against 0.2727 for abstracts. It is wired, tested and leak-filtered, so it can be turned on for a single query, but it does not become the default on this evidence. |
| junk sections (references, captions, acknowledgements, affiliations) | **excluded from the index** | kept out not because it raised recall — share of ceiling moved 0.1260 to 0.1289, a rounding error — but because 17 of 72 "relevant" labels were junk matches on page ranges and panel numbers. The index and the labels are now honest; see section 3b. |
| section filtering / weighting | **off** | measured and lost: 0.0725 unfiltered against 0.0433 for both Results+Methods-only and Results-weighted. The filter can reach only 45.5% of the relevant passages, because introduction holds 32.7% of them. Section 3b has the cause. |
| chunking | 700/140 for abstracts, 1600/320 for full text | a 700-character window over a whole paper splits a Results paragraph; the chunk statistics confirm no residue range was cut in either corpus. |
| keyword arm | **kept on** | 0.0417 on abstracts, which is weak, but switching an arm off on 4 scorable cases would be fitting the pipeline to the corpus. |
| cross-encoder rerank | **kept on** | it is what recovers the fused ranking: 0.0417 fused against 0.2500 after reranking on the abstract corpus. |

### What this round did not establish

- **4 and 5 scorable cases.** Every figure here moves by 0.2 or more when one case changes.
- **Only recall@5 was measured.** Whether the agent's answers improve is a different question,
  measured by the benchmark; see the note below.
- **Open-access coverage is uneven**, so the full-text corpus is much deeper for three pairs
  and barely changed for two.
- **Whether a better weighting exists.** One fitted to the enrichment figures in section 3b
  would score higher, and is deliberately absent: it would be read off the same cases it was
  then scored on. Establishing it needs cases held out from this measurement.

### The benchmark was re-run, and the score did not go up

| | this run | previous | change |
|---|---|---|---|
| agent | **0.70** | 0.733 | −0.033 |
| no-tool baseline | **0.63** | 0.667 | −0.037 |
| agent − baseline | **+0.07** | +0.067 | unchanged |

5 pairs × 3 runs × 2 arms, live, `deepseek-chat`, 2026-12-25T00:04:15Z. Both arms fell by about
0.03 and the gap is the same; at this sample size that is run-to-run noise, which is the only
reading the report itself permits. Reproduce with `python scripts/run_benchmark.py --runs 3`.

**Nothing in this round raised the benchmark score, and nothing here claims it did.** The only
default behaviour the retrieval work changed is the embedding model, switched on the previous
round; section filtering and full text were both measured and left off. What this round bought
is retrieval that is correctly wired — SPECTER2 was being measured without its adapter, and the
embedding cache would have served one configuration's vectors for another's — and three
hypotheses tested instead of assumed. Not a higher number.
