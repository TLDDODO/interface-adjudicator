# The retrieval pipeline (T7)

`agent/rag.py` turns PubMed abstracts into passages the model is allowed to cite, and then
checks what it did with them. Six stages, each with its own switch and its own number, so
"the RAG helped" is a measurement rather than a claim. The numbers themselves are in
[`results/rag_metrics.md`](../results/rag_metrics.md), produced by
`python scripts/run_rag_eval.py`; none of them is typed by hand.

## Why this replaced a single `urlopen`

Before T7, `agent/literature.py` fetched a block of abstract text and handed ~4000
characters of it to the model, which answered in prose. Nothing tied a sentence in the
answer to a sentence in the corpus, so a wrong region and a right region looked identical
from the outside. Every stage below exists to narrow the gap between "the model said it" and
"a paper said it".

| # | stage | switch | what it is for | its metric |
|---|---|---|---|---|
| 1 | parse | `RAG_CLEAN` | PubMed XML → records with a PMID, year and publication types, publisher boilerplate and section labels stripped. A record with no PMID is dropped: a passage that cannot be cited is useless to a pipeline whose point is citable evidence. | `no_cleaning` ablation |
| 2 | chunk | `RAG_CHUNK_SIZE`, `RAG_CHUNK_OVERLAP` | overlapping passages cut at sentence boundaries where possible, so a residue range is not split in half. Overlap exists because the answer often sits across a sentence boundary. | `small_chunks` ablation |
| 3 | embed | `RAG_VECTOR` | `BAAI/bge-small-en-v1.5` (384 dims, ONNX, no PyTorch) into a local FAISS inner-product index over L2-normalised vectors, i.e. cosine similarity. | part of `recall@k vector` |
| 4 | retrieve | `RAG_VECTOR`, `RAG_KEYWORD` | two arms. The dense arm finds paraphrases ("the first ubiquitin-like domain" for "UBL1"); the keyword arm (BM25-lite, idf-weighted, length-normalised) finds the exact tokens a dense model blurs — residue numbers, accessions, mutant names. Reciprocal rank fusion merges them without needing their scores to be comparable. | `recall@k vector`, `recall@k keyword`, `recall@k fused`, each measured separately |
| 5 | rerank | `RAG_RERANK` | a cross-encoder (`Xenova/ms-marco-MiniLM-L-6-v2`) reads each query–passage pair together instead of comparing two independent vectors, and reorders the candidates. It cannot add a passage retrieval missed; it raises the chance the right one is inside the top-k the model actually reads. | `recall@k after rerank` and how often the top-k changed |
| 6 | generate + verify | `RAG_VERIFY` | the model answers as JSON, citing `[PMID:…]` from the passages it was given, and every citation is then checked against the retrieved set. A PMID it was not given is a failure, recorded as such. | `all citations verified`, and the two hallucination rates |

Also: `RAG_TOP_K` (passages the model reads, default 5) and `RAG_CANDIDATES` (candidates
reranking chooses from, default 20).

## What goes through this pipeline, and what does not

Stated plainly, because "we rebuilt the literature path" would otherwise overclaim:

* **Goes through it:** `agent/literature.py`'s `retrieve_binding_region`, which is what
  `analysis/build_report.py` (the report and the T3 dossier) uses, and `scripts/run_rag_eval.py`.
* **Does not:** `agent/tools.py`'s `search_literature` — the tool the hand-written ReAct loop
  actually calls during an adjudication. It still returns raw abstracts for the model to read.
  So **the agent run's literature evidence is not RAG-grounded**; the benchmark scores in the
  README were produced with the unchanged tool. Routing the agent's tool through this pipeline
  would change what the model sees on every case and would need the benchmark re-run to say
  whether it helps; that was not done here, and nothing in this repository should be read as
  claiming it was.

## The two hallucination kinds, and what measuring them does not cover

They are counted separately because they have different causes and different fixes.

* **Intrinsic** — the answer names a residue span that the passages it *cites* do not state,
  while some other retrieved passage does. The source was in front of it and was
  contradicted. Better retrieval does not fix this; grounding the generation does.
* **Extrinsic** — the answer names a span that **no** retrieved passage states, or cites a
  PMID it was never given. Nothing it read supports it. Retrieval and citation verification
  are what bear on this.

Both are measured mechanically, on **residue spans and citations only**. That is a
deliberate, narrow choice: it is computable, reproducible and cannot be nudged. It also
means the measurement misses things, and the honest list is:

* prose that misdescribes a passage without naming a different span is **not** counted;
* a domain *name* that contradicts the passage ("C-terminal" where the passage says
  "N-terminal") is **not** counted, because matching domain vocabulary reliably would need
  its own judgement;
* a span that is right for the wrong reason counts as grounded;
* there is no human adjudication anywhere in these numbers.

So read the two rates as a floor on hallucination, not a measurement of all of it.

## How relevance is defined for the recall numbers

A passage counts as relevant when it states a **residue** span overlapping the reference
interface for that pair, and the reference comes from a committed file — the benchmark
ground truth from PDBe for the five benchmark pairs, or the cited UBL1 6–81 expectation for
FAT10–MAD2 (an expectation, not ground truth; no experimental FAT10–MAD2 complex exists).

The rule is one function, `agent/rag.relevant_ids`, used by both measurement scripts so they
cannot drift. It has two parts, and both were added after
[`results/retrieval_diagnosis.md`](../results/retrieval_diagnosis.md) found the first version
of this metric was not measuring retrieval at all:

- **The range must be introduced as residues.** The first version matched any number
  range. `45-50% of CRC` and `Cell 74, 205-214` are what the loose pattern matches and the
  strict one does not — they are **examples pinned in `tests/test_r1_retrieval_fix.py`, not
  audited labels**; which labels the rule actually removed in the measured corpus is listed
  in `results/retrieval_diagnosis.md` and in the JSON's `label_audit`, each with its text.
  Three forms count as residue context: `residues 15-29` and its variants, a name with the
  range attached (`Raf55-132`), and the range followed by the protein (`1-130 of raf-1`).
- **A range more than twice the width of the reference interface is dropped.** A construct
  boundary — `residues 1-147 of raf-1` against the 21–56 effector region — overlaps
  arithmetically while saying nothing about the interface.

Two forms are deliberately **not** matched, with the reason recorded in `agent/rag.py`:
`p21(141-160)`, because a rule for it also matched `IC50(20-30) nM`, and `95-CCAVFRL-101`,
where the range is written around the sequence itself. A false positive corrupts the labels,
which is what went wrong the first time; a false negative only makes recall a lower bound.

A passage that describes the right region in words without numbers also counts as **not**
relevant, so every recall figure is a lower bound on what retrieval really found.

Leakage is applied before anything is indexed: for a benchmark pair the PMIDs of the papers
reporting that pair's own complex are removed, by the same `agent/leakage.py` path the agent
uses. See `docs/benchmark_design.md` §5.

## Dependencies and degradation

`fastembed` and `faiss-cpu` are optional (`pip install -r requirements-rag.txt`). Without
them the vector and rerank stages switch themselves off, record the reason in
`retrieval.notes`, and the keyword arm carries the query — the pipeline degrades instead of
failing, like every other upstream in this repository. `agent/rag.available()` reports which
backends are installed. Model files are fetched from the Hugging Face hub on first use;
`HF_HUB_DISABLE_XET=1` is set by default so the classic CDN path is used.

## What was broken, and what fixed it

Every number in this section is written by `python scripts/generate_docs.py` from
`results/retrieval_diagnosis.json`.

<!-- GENERATED:DIAGNOSIS:START -->
Measured by `python scripts/diagnose_retrieval.py` at 2026-12-24T16:04:36Z over 6 cases, of which **4 have any passage that counts as relevant**. Three defects, only the third of them about retrieval quality:

1. **The labels counted any number range as a residue range.** The loose rule produced 21 labels across these cases; requiring residue context leaves 20, and dropping construct-width ranges leaves 15. Every removed label is listed in the JSON under `label_audit`.
2. **The corpus was fetched newest-first and was too small.** `search_pubmed` sent no `sort`, so PubMed returned the newest papers naming both proteins and the structural papers that state residues never arrived. With `sort=relevance` and 25 abstracts they do.
3. **The query was embedded without the model's instruction prefix**, which `BAAI/bge-small-en-v1.5` is trained to expect on the query side only.

| arm | recall@5 | without the query prefix | with rerank off |
|---|---|---|---|
| vector | 0.21 | 0.21 | 0.21 |
| keyword | 0.04 | 0.04 | 0.04 |
| fused before rerank | 0.04 | 0.04 | 0.04 |
| final after rerank | 0.25 | 0.25 | 0.04 |

**The query prefix changed nothing measurable here** (0.21 either way).
It was fixed because the model is asymmetric and embedding both sides bare is wrong whatever the metric says, not because it bought anything on these cases.

| configuration | recall@5 |
|---|---|
| vector + keyword + rerank (current default) | 0.25 **(best measured)** |
| vector + keyword, no rerank | 0.04 |
| vector only + rerank | 0.25 **(best measured)** |
| vector only, no rerank | 0.21 |
| keyword only + rerank | 0.21 |
| keyword only, no rerank | 0.04 |

The best measured configuration is vector + keyword + rerank (current default) and vector only + rerank. The keyword arm is the weak one on this corpus and reciprocal rank fusion costs more than it adds — fusing a weak ranking with a better one drags the better one down, which is why the fused row sits below the vector row. The cross-encoder is what recovers it. **No arm is switched off**: the current default is already tied for best end to end, and switching one off on 4 scored cases would be over-fitting. What this does reverse is the earlier conclusion that reranking hurt, and the attribution table in `results/retrieval_diagnosis.md` says why: on the corpus that conclusion was measured on, reranking did lower recall under every labelling rule. It was right about its corpus, and the corpus is what changed under it.

<!-- GENERATED:DIAGNOSIS:END -->

## The embedding model: a domain model was tried, and it lost

An earlier version of this document said no biomedical embedding model could be used here,
because fastembed ships none. **That was wrong and is withdrawn.** The models need `torch`
and `transformers`, which install from PyPI in this environment; `agent/rag.py` now has a
small transformers backend beside the fastembed one, with the pooling each model's card
specifies (CLS for MedCPT and SPECTER2, mean for the PubMedBERT sentence model) and MedCPT's
two-tower query/article split.

Five models were then measured on one corpus with one set of labels. The table, the per-case
numbers and the reproduction command are in
[`results/retrieval_v2.md`](../results/retrieval_v2.md); the short version is that **all
three biomedical or scientific encoders scored below both general-purpose models**, and the
two weakest also dragged the end-to-end figure down where reranking could not recover it.

Why that is less surprising than it looks: what this pipeline retrieves is *a passage that
states a residue range*. That is a numeric-pattern question, not the topical-similarity
question a domain encoder is trained for. A model that better understands that two papers are
both about MDM2 does not thereby rank the one containing "residues 15-29" higher. With 4
scorable cases the differences are also one or two passages wide, so the ordering between the
two general models is not something to act on.

**No default was changed on this evidence.** Switching the default to the model that leads by
one passage would be fitting the default to the corpus.

## What the measurement actually said

Every number in this section is written by `python scripts/generate_docs.py` from
`results/rag_metrics.json`, so it cannot drift out of step with the measurement.

<!-- GENERATED:RAGFINDINGS:START -->
Measured by `python scripts/run_rag_eval.py` at 2026-12-24T23:15:38Z over 6 questions, of which **4 had any passage that counts as relevant** under the numeric definition above. Every recall figure below rests on those 4. They are reported because the alternative is reporting nothing, not because they settle anything.

These numbers supersede the first measurement of this pipeline, which was taken before `results/retrieval_diagnosis.md` found that the corpus was fetched in PubMed's own order and held almost no passage stating an interface residue. That report's attribution table holds each factor fixed in turn: the corpus is what the original figures came from, and the labelling rule - also too loose - moved them little. The earlier figures are superseded, not reinterpreted.

* **The dense arm carried retrieval; the keyword arm did not.** Dense recall@5 was 0.25 against the keyword arm's 0.04. The keyword arm is kept because it is what matches an exact identifier - an accession or a residue number written the way the question writes it - and because this evaluation cannot see a paraphrase at all.
* **The cross-encoder reranker helped**: recall@5 0.04 without it, 0.25 with it, changing the top-k on 5 of 6 questions. This reverses the first measurement of this stage. `results/retrieval_diagnosis.md` attributes the reversal: on the corpus the first measurement used, reranking did lower recall under every labelling rule - that finding was right about its corpus, and the corpus is what changed under it.
* **Hallucination rates: 0% intrinsic and 17% extrinsic over 6 answers, with 100% of citations verified.** 6 of the 18 answers generated across all configurations named a residue span at all, so unlike the first measurement of this pipeline the span check had something to check. The flagged answers are in the JSON with their spans: on `mdm2_p53` the answer claimed 1-100 while the retrieved passages state 15-29, 18-26. Read the pair before reading the rate - an answer that moves a retrieved span by one residue and an answer that invents a region both count as one extrinsic hallucination here, and they are not the same failure.
<!-- GENERATED:RAGFINDINGS:END -->
