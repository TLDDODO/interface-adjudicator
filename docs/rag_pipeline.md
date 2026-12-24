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

A passage counts as relevant when it states a residue span overlapping the reference
interface for that pair, and the reference comes from a committed file — the benchmark
ground truth from PDBe for the five benchmark pairs, or the cited UBL1 6–81 expectation for
FAT10–MAD2 (an expectation, not ground truth; no experimental FAT10–MAD2 complex exists). A
passage that describes the right region in words without numbers counts as **not** relevant,
so every recall figure is a lower bound on what retrieval really found.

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

## What the measurement actually said

Every number in this section is written by `python scripts/generate_docs.py` from
`results/rag_metrics.json`, so it cannot drift out of step with the measurement.

<!-- GENERATED:RAGFINDINGS:START -->
Measured by `python scripts/run_rag_eval.py` at 2026-12-24T11:14:22Z over 6 questions, of which **2 had any passage that counts as relevant** under the numeric definition above. Every recall figure below rests on those 2. They are reported because the alternative is reporting nothing, not because they settle anything.

* **The keyword arm did the work; the dense arm contributed nothing.** Dense recall@5 was 0.00 against the keyword arm's 0.75. Not surprising once stated plainly: the target is a residue range, and exact numbers are what embeddings are worst at and BM25 is best at. The dense arm is kept because it is the half that finds paraphrases, which this evaluation cannot see - relevance here is numeric, so a passage saying "the first ubiquitin-like domain" with no numbers counts as irrelevant even when it is the answer.
* **The cross-encoder reranker made retrieval worse**: recall@k 0.75 without it, 0.25 with it. It changed the top-k on 5 of 6 questions, so it is doing something - the something is demoting the passages that carry the residue ranges. `Xenova/ms-marco-MiniLM-L-6-v2` is trained on web-search relevance, where a passage dense with digits is usually not the answer; here it is. **Recommendation: `RAG_RERANK=off` on this corpus.** The default is left on, because flipping a default on 2 scored questions would be over-fitting a configuration to almost no data, and because the stage is required to exist and be measurable. If a larger question set confirms the direction, the right move is to delete the stage and record it, not to keep it switched off quietly.
* **Both hallucination rates were 0% intrinsic and 0% extrinsic over 6 answers, with 100% of citations verified** - and none of the 18 answers generated across all configurations named a residue span at all. The check is span-based, so it had nothing to contradict: the rates say nothing was invented, not that a span-level claim survived checking. The citation figure is the part that was genuinely exercised. On the FAT10-MAD2 question the model reported that the passages give no residue numbers and left the region empty, which is the behaviour wanted and also the easiest case to get right.
<!-- GENERATED:RAGFINDINGS:END -->
