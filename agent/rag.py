"""T7 - the retrieval pipeline behind the literature evidence.

Six stages, each with its own switch and its own metric:

  1. parse     PubMed XML -> records (PMID, year, publication types, title, abstract),
               with the boilerplate stripped.                      `clean`
  2. chunk     records -> overlapping passages of a configurable size.
               `chunk_size`, `chunk_overlap`
  3. embed     passages -> vectors in a local FAISS index.          `use_vector`
  4. retrieve  vector search and keyword search, each scored on its own, then fused.
               `use_vector`, `use_keyword`
  5. rerank    a cross-encoder reorders the fused candidates.       `use_rerank`
  6. generate  the model answers citing ONLY retrieved passages, and every citation is
               checked against the retrieved set afterwards.        `verify_citations`

Why each stage is here, in terms of what it stops:
  * parsing and chunking give every passage a PMID, so a citation can be checked at all;
  * retrieval decides what the model is allowed to see - it cannot cite what it never got;
  * reranking raises the chance the right passage is inside the top-k the model reads;
  * citation verification catches the answer that cites a PMID it was not given.

Two kinds of hallucination are counted separately (see `score_answer`):
  * INTRINSIC - the passage the answer cites does say something, and the answer contradicts
    it (it names a different region or a different residue span);
  * EXTRINSIC - the answer asserts something no retrieved passage supports at all.
Both are measured mechanically, on residue spans and region names, not by judging prose;
`docs/rag_pipeline.md` states exactly what that does and does not cover.

The heavy dependencies (fastembed, faiss) are optional: `available()` says whether they are
installed, and every stage that needs them degrades to the keyword path with a recorded
reason rather than failing.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import net

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
# Chosen by measurement, not by reputation: higher dense recall@5 than bge-small on both the
# abstract and the full-text corpus, and about 20x faster to embed the same passages. Three
# biomedical encoders (MedCPT, PubMedBERT, SPECTER2) all scored lower. The table and the
# reproduction command are in results/retrieval_v2.md. Override with RAG_EMBED_MODEL.
EMBED_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
RERANK_MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"

# fastembed reaches the Hub through its Xet backend by default, which not every network
# allows; the classic CDN path works everywhere the Hub itself does.
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

_MODELS: dict[str, object] = {}


def _flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "off", "false", "no", "")


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ[name])
    except (KeyError, ValueError):
        return default


@dataclass
class RagConfig:
    """Every stage can be switched off on its own, so each one's contribution is measurable."""
    clean: bool = field(default_factory=lambda: _flag("RAG_CLEAN", True))
    # Section-aware retrieval (A4). `sections` restricts the index to those sections;
    # `section_weights` instead multiplies a passage's dense score by its section's weight,
    # which keeps every passage reachable. Both default to off, so the pipeline behaves
    # exactly as before unless a measurement turns one on.
    sections: tuple[str, ...] | None = None
    section_weights: dict | None = None
    chunk_size: int = field(default_factory=lambda: _int("RAG_CHUNK_SIZE", 700))
    chunk_overlap: int = field(default_factory=lambda: _int("RAG_CHUNK_OVERLAP", 140))
    use_vector: bool = field(default_factory=lambda: _flag("RAG_VECTOR", True))
    use_keyword: bool = field(default_factory=lambda: _flag("RAG_KEYWORD", True))
    use_rerank: bool = field(default_factory=lambda: _flag("RAG_RERANK", True))
    verify_citations: bool = field(default_factory=lambda: _flag("RAG_VERIFY", True))
    embed_model: str = field(default_factory=lambda: os.environ.get("RAG_EMBED_MODEL")
                             or EMBED_MODEL)
    query_prefix: bool = field(default_factory=lambda: _flag("RAG_QUERY_PREFIX", True))
    # 20, not 5. top_k is how many passages the generator is given to read; it is not a
    # scoring threshold and nothing in agent/scoring.py depends on it. Measured with the pool
    # fixed at 50 (results/topk_sweep.md): recall 0.250 -> 0.667 unreranked and 0.208 -> 0.750
    # reranked. The 0.917 "ceiling" of the k=5 measurement was an artefact of the cut - five
    # slots cannot hold six relevant passages - and is 1.000 from k=10 up. The cost is prompt
    # tokens at generation, recalibrated in config/budgets.yaml.
    top_k: int = field(default_factory=lambda: _int("RAG_TOP_K", 20))
    # 50. This was measured twice and the answer changed when top_k did, so both are recorded.
    # With top_k=5 a larger pool bought nothing: top-20/50/100 held 0.667/0.917/1.000 of the
    # relevant passages and recall@5 after reranking was 0.208 at all three
    # (results/retrieval_depth.md), so the default was put back to 20. With top_k=20 the pool
    # matters again, because a pool equal to k leaves the reranker nothing to promote from:
    # at k=20 reranking a top-50 pool scores 0.750 against 0.667 unreranked
    # (results/topk_sweep.md). Knob: RAG_CANDIDATES.
    candidates: int = field(default_factory=lambda: _int("RAG_CANDIDATES", 50))
    rerank_model: str = field(default_factory=lambda: os.environ.get("RAG_RERANK_MODEL")
                              or RERANK_MODEL)
    # Off with RAG_SPAN_BONUS=0, so the stage has its own switch and its own measurement.
    span_bonus: float = field(default_factory=lambda: float(
        os.environ.get("RAG_SPAN_BONUS", SPAN_BONUS)))

    def as_dict(self) -> dict:
        return asdict(self)


def available() -> dict:
    """Which optional backends are installed. Never raises."""
    out = {}
    for mod in ("fastembed", "faiss"):
        try:
            __import__(mod)
            out[mod] = True
        except Exception:
            out[mod] = False
    return out


# --- stage 1: parse ----------------------------------------------------------------------
BOILERPLATE = (
    r"©\s*\d{4}.*$", r"Copyright\s*©.*$", r"All rights reserved\.?",
    r"This article is protected by copyright.*$",
    r"^\s*(?:BACKGROUND|OBJECTIVES?|METHODS?|RESULTS?|CONCLUSIONS?|AIM|PURPOSE)\s*:\s*",
)


def clean_text(text: str) -> str:
    """Strip publisher boilerplate and section headers; collapse whitespace."""
    out = text or ""
    for pattern in BOILERPLATE:
        out = re.sub(pattern, " ", out, flags=re.I | re.M)
    return re.sub(r"\s+", " ", out).strip()


def fetch_pubmed_xml(pmids) -> str:
    ids = ",".join(str(p) for p in pmids)
    url = f"{EUTILS}/efetch.fcgi?db=pubmed&rettype=abstract&retmode=xml&id={ids}"
    return net.fetch(url, source="PubMed").decode("utf-8", "replace")


def parse_records(xml_text: str, *, clean: bool = True) -> list[dict]:
    """PubMed XML -> one record per article. A record without a PMID is dropped: a passage
    that cannot be cited is of no use to a pipeline whose point is citable evidence."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    records = []
    for art in root.iter("PubmedArticle"):
        pmid_el = art.find(".//MedlineCitation/PMID")
        pmid = (pmid_el.text or "").strip() if pmid_el is not None else ""
        if not pmid:
            continue
        title = "".join(art.find(".//ArticleTitle").itertext()) if \
            art.find(".//ArticleTitle") is not None else ""
        parts = []
        for ab in art.iter("AbstractText"):
            label = (ab.get("Label") or "").strip()
            body = "".join(ab.itertext()).strip()
            parts.append(f"{label}: {body}" if label and not clean else body)
        abstract = " ".join(p for p in parts if p)
        year = ""
        for tag in (".//ArticleDate/Year", ".//PubDate/Year", ".//PubMedPubDate/Year"):
            el = art.find(tag)
            if el is not None and (el.text or "").strip():
                year = el.text.strip()
                break
        pubtypes = sorted({(pt.text or "").strip() for pt in art.iter("PublicationType")
                           if (pt.text or "").strip()})
        records.append({
            "pmid": pmid, "year": year, "publication_types": pubtypes,
            "title": clean_text(title) if clean else title.strip(),
            "abstract": clean_text(abstract) if clean else abstract.strip(),
        })
    return records


# --- stage 2: chunk ------------------------------------------------------------------------
def chunk_records(records, *, size: int = 700, overlap: int = 140) -> list[dict]:
    """Overlapping passages, split on sentence boundaries where possible so a residue range
    is not cut in half."""
    size = max(50, int(size))
    overlap = max(0, min(int(overlap), size - 1))
    chunks = []
    for rec in records:
        # A full-text record carries `sections` (so each passage can record which part of the
        # paper it came from) or plain `text`; an abstract record carries title + abstract.
        # One chunker for all three, so the corpora stay comparable at every later stage.
        if rec.get("sections"):
            for part in rec["sections"]:
                for ch in chunk_records(
                        [{**rec, "sections": None, "text": part["text"]}],
                        size=size, overlap=overlap):
                    ch["id"] = f"{ch['id']}@{part['section']}{len(chunks)}"
                    ch["section"] = part["section"]
                    chunks.append(ch)
            continue
        text = (rec.get("text") or f"{rec.get('title', '')} {rec.get('abstract', '')}").strip()
        if not text:
            continue
        start, index = 0, 0
        while start < len(text):
            end = min(len(text), start + size)
            if end < len(text):
                cut = text.rfind(". ", start + size // 2, end)
                if cut != -1:
                    end = cut + 1
            body = text[start:end].strip()
            if body:
                chunks.append({
                    "id": f"{rec['pmid']}#{index}", "pmid": rec["pmid"],
                    "year": rec.get("year"),
                    "publication_types": rec.get("publication_types") or [], "text": body,
                    "source_kind": rec.get("source_kind", "abstract"),
                    "section": rec.get("section", "abstract"),
                })
                index += 1
            if end >= len(text):
                break
            start = max(end - overlap, start + 1)
    return chunks


# --- stage 3: embed into a local vector store -----------------------------------------------
# Models fastembed does not ship. These are loaded with transformers instead, which is the
# only way to reach a biomedical-domain retrieval encoder: MedCPT and the PubMedBERT
# sentence models are not in fastembed's catalogue. Each entry says how that model turns
# token states into one vector, because getting the pooling wrong silently produces a
# working-looking encoder that retrieves badly.
TRANSFORMERS_MODELS = {
    # NCBI's own retrieval encoders, trained on PubMed click logs. Asymmetric: the query and
    # the article go through different encoders, which is why both names appear here.
    "ncbi/MedCPT-Query-Encoder": {"pooling": "cls", "max_len": 64,
                                  "passage_model": "ncbi/MedCPT-Article-Encoder"},
    "ncbi/MedCPT-Article-Encoder": {"pooling": "cls", "max_len": 512},
    # PubMedBERT fine-tuned for sentence similarity; symmetric, mean pooling.
    "NeuML/pubmedbert-base-embeddings": {"pooling": "mean", "max_len": 512},
    # SPECTER2. The base encoder alone is not SPECTER2: the model card says to load the
    # proximity adapter on top of it, which is what makes it a retrieval model. Loaded with
    # the `adapters` library; without the adapter this is a plain SciBERT-family encoder and
    # its numbers say nothing about SPECTER2.
    "allenai/specter2_base": {"pooling": "cls", "max_len": 512,
                              "adapter": "allenai/specter2"},
}


def _embedder(model: str | None = None):
    name = model or EMBED_MODEL
    if name not in _MODELS:
        if name in TRANSFORMERS_MODELS:
            _MODELS[name] = _TransformersEmbedder(name, TRANSFORMERS_MODELS[name])
        else:
            from fastembed import TextEmbedding
            _MODELS[name] = TextEmbedding(name)
    return _MODELS[name]


class _TransformersEmbedder:
    """Enough of fastembed's interface to stand in for it: `.embed(texts)` yields vectors.

    Kept deliberately small - it exists so a domain model can be measured against the
    general one on the same corpus, not to become a second embedding stack.
    """

    def __init__(self, name: str, spec: dict):
        import torch
        from transformers import AutoTokenizer
        self.name, self.spec, self.torch = name, spec, torch
        self.tokenizer = AutoTokenizer.from_pretrained(name)
        if spec.get("adapter"):
            from adapters import AutoAdapterModel
            self.model = AutoAdapterModel.from_pretrained(name)
            loaded = self.model.load_adapter(spec["adapter"], source="hf",
                                             load_as="retrieval", set_active=True)
            # load_adapter(set_active=True) alone leaves the adapter loaded but inactive in
            # the forward pass - the library warns "none are activated". Setting it here is
            # what makes the forward pass actually use it; the assertion below is the check,
            # because an inactive adapter silently gives plain base-model vectors.
            self.model.set_active_adapters(loaded)
            assert self.model.active_adapters is not None, "adapter loaded but not active"
            self.adapter = f"{spec['adapter']} (active: {self.model.active_adapters})"
        else:
            from transformers import AutoModel
            self.model = AutoModel.from_pretrained(name)
            self.adapter = None
        self.model.eval()

    def embed(self, texts: list[str]):
        torch = self.torch
        out = []
        for i in range(0, len(texts), 16):
            batch = self.tokenizer(texts[i:i + 16], padding=True, truncation=True,
                                   max_length=self.spec["max_len"], return_tensors="pt")
            with torch.no_grad():
                states = self.model(**batch).last_hidden_state
            if self.spec["pooling"] == "cls":
                vec = states[:, 0, :]
            else:
                mask = batch["attention_mask"].unsqueeze(-1).float()
                vec = (states * mask).sum(1) / mask.sum(1).clamp(min=1e-9)
            out.extend(v.numpy() for v in vec)
        return out


# bge-v1.5 is trained asymmetrically: passages are embedded bare, queries behind this
# instruction. Embedding both sides bare - which this did until the diagnosis - puts the
# query in the wrong place in the space. The prefix is the model card's own wording.
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


EMBED_CACHE_DIR = os.environ.get("RAG_EMBED_CACHE")        # unset = no caching


def _model_signature(name: str) -> str:
    """What the cache key must cover besides the model name.

    Two vectors from `allenai/specter2_base` are not the same thing with and without its
    proximity adapter (measured cosine 0.95, not 1.0), so the adapter, the pooling and the
    document-side tower all belong in the key. Without this a cached entry from an earlier
    configuration is served for a later one.
    """
    spec = TRANSFORMERS_MODELS.get(name) or {}
    return "|".join([name, str(spec.get("adapter")), str(spec.get("pooling")),
                     str(spec.get("passage_model")), str(spec.get("max_len"))])


def _embed_cache_path(name: str, texts: list[str]):
    """Where a batch of vectors is cached, or None when caching is off.

    Embedding a full-text corpus takes tens of minutes of CPU, and a comparison re-embeds the
    same passages once per model. The key covers the model and the exact texts, so a changed
    corpus or a changed model misses rather than returning the wrong vectors.
    """
    if not EMBED_CACHE_DIR:
        return None
    h = hashlib.sha256(_model_signature(name).encode())
    for t in texts:
        h.update(b"\x00")
        h.update(t.encode())
    d = Path(EMBED_CACHE_DIR)
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{h.hexdigest()[:32]}.npy"


def embed(texts: list[str], *, model: str | None = None, query: bool = False,
          query_prefix: bool = True):
    import numpy as np
    texts = list(texts)
    name = model or EMBED_MODEL
    if query and query_prefix and name.startswith("BAAI/bge"):
        texts = [QUERY_PREFIX + t for t in texts]
    # MedCPT is a two-tower model: queries and articles have their own encoder, and using one
    # for both is the same category of mistake as dropping bge's query prefix.
    spec = TRANSFORMERS_MODELS.get(name)
    if spec and not query and spec.get("passage_model"):
        name = spec["passage_model"]
    cache = _embed_cache_path(name, texts)
    if cache is not None and cache.exists():
        return np.load(cache)
    vectors = np.asarray(list(_embedder(name).embed(texts)), dtype="float32")
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    vectors = vectors / np.clip(norms, 1e-12, None)     # cosine via inner product
    if cache is not None:
        tmp = cache.with_suffix(".tmp.npy")             # atomic: a killed run leaves no
        np.save(tmp, vectors)                           # half-written cache entry
        tmp.replace(cache)
    return vectors


class VectorStore:
    """A FAISS inner-product index over the chunk vectors, built in memory for one run.

    The vectors are normalised, so inner product is cosine similarity. Nothing is written to
    disk: a corpus is a handful of abstracts and rebuilding it costs less than keeping a
    cache honest. (The HTTP responses behind it *are* cached - see agent/httpcache.py.)
    """

    def __init__(self, chunks: list[dict], *, model: str | None = None,
                 query_prefix: bool = True):
        import faiss
        self.chunks = chunks
        self.model = model or EMBED_MODEL
        self.query_prefix = query_prefix
        vectors = embed([c["text"] for c in chunks], model=self.model)
        self.index = faiss.IndexFlatIP(vectors.shape[1])
        self.index.add(vectors)
        self.dim = int(vectors.shape[1])

    def search(self, query: str, k: int, *, section_weights: dict | None = None
               ) -> list[tuple[dict, float]]:
        if not self.chunks:
            return []
        vector = embed([query], model=self.model, query=True, query_prefix=self.query_prefix)
        # With weights, more candidates are pulled before weighting, otherwise a boosted
        # passage outside the first k could never be promoted into it.
        want = min(len(self.chunks), k * 4 if section_weights else k)
        scores, idx = self.index.search(vector, want)
        hits = [(self.chunks[i], float(s)) for i, s in zip(idx[0], scores[0]) if i >= 0]
        if section_weights:
            hits = [(c, s * float(section_weights.get(c.get("section", "abstract"), 1.0)))
                    for c, s in hits]
            hits.sort(key=lambda x: -x[1])
        return hits[:k]


# --- stage 4: hybrid retrieval ---------------------------------------------------------------
_WORD = re.compile(r"[A-Za-z0-9\-]+")


def _tokens(text: str) -> list[str]:
    return [w.lower() for w in _WORD.findall(text or "")]


def keyword_search(chunks: list[dict], query: str, k: int) -> list[tuple[dict, float]]:
    """BM25-lite: idf-weighted term overlap with length normalisation. Deterministic, needs
    no model, and catches the exact identifiers (residue numbers, accessions) that a dense
    model blurs."""
    if not chunks:
        return []
    docs = [_tokens(c["text"]) for c in chunks]
    df = Counter(t for d in docs for t in set(d))
    n = len(docs)
    avg = sum(len(d) for d in docs) / n
    q = [t for t in _tokens(query) if t]
    scored = []
    for chunk, doc in zip(chunks, docs):
        counts = Counter(doc)
        score = 0.0
        for term in q:
            tf = counts.get(term, 0)
            if not tf:
                continue
            idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
            score += idf * (tf * 2.5) / (tf + 1.5 * (0.25 + 0.75 * len(doc) / avg))
        if score > 0:
            scored.append((chunk, score))
    scored.sort(key=lambda x: (-x[1], x[0]["id"]))
    return scored[:k]


def fuse(*ranked_lists, k: int = 60) -> list[tuple[dict, float]]:
    """Reciprocal rank fusion: combines rankings without needing their scores to be
    comparable."""
    scores: dict[str, float] = {}
    by_id: dict[str, dict] = {}
    for ranked in ranked_lists:
        for rank, (chunk, _score) in enumerate(ranked, 1):
            scores[chunk["id"]] = scores.get(chunk["id"], 0.0) + 1.0 / (k + rank)
            by_id[chunk["id"]] = chunk
    order = sorted(scores.items(), key=lambda x: (-x[1], x[0]))
    return [(by_id[i], s) for i, s in order]


# --- stage 5: rerank ---------------------------------------------------------------------------
def _reranker(name: str | None = None):
    name = name or RERANK_MODEL
    key = f"rerank:{name}"                     # keyed by name: a comparison loads two of them
    if key not in _MODELS:
        from fastembed.rerank.cross_encoder import TextCrossEncoder
        _MODELS[key] = TextCrossEncoder(name)
    return _MODELS[key]


RERANK_CACHE_DIR = os.environ.get("RAG_RERANK_CACHE")      # unset = no caching


def _rerank_cache_path(model: str, query: str, texts: list[str]):
    """Where a batch of cross-encoder scores is cached, or None when caching is off.

    Keyed the same way as the embedding cache, and for the same reason: the key covers the
    **reranker's model name** as well as the query and the exact candidate texts, so scores
    from one reranker are never served for another. A cross-encoder scores (query, passage)
    pairs, so the query is part of the key in a way it is not for an embedding batch.
    """
    if not RERANK_CACHE_DIR:
        return None
    h = hashlib.sha256(model.encode())
    h.update(b"\x00?")
    h.update(query.encode())
    for t in texts:
        h.update(b"\x00")
        h.update(t.encode())
    d = Path(RERANK_CACHE_DIR)
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{h.hexdigest()[:32]}.npy"


# How much a passage that actually states a residue range is favoured over one that does not.
#
# Why a signal is needed at all: the cross-encoder ranks TOPICAL relevance, while a passage is
# only useful here if it STATES a residue range. In pcna_cdn1a's corpus just 8 of 89 passages
# contain one, and the reranked top-5 held none of the six labelled relevant - it promoted
# passages discussing PCNA-p21 that give no numbers (results/rerank_wiring.md).
#
# The detector is not a new one: it is spans(require_context=True), the same function the
# relevance labelling uses to decide whether a passage SUPPORTS a residue claim, so the signal
# and the label read the text through identical code.
#
# The size is anchored, not fitted: the cross-encoder's observed range on this corpus is about
# +8.5 for a clearly relevant passage to -11.3 for a clearly irrelevant one, roughly 20 wide.
# A quarter of that lets a range-bearing passage overtake near neighbours without jumping a
# decisively better one. It was NOT chosen by trying values and keeping the best.
SPAN_BONUS = 5.0


def _span_bonus(chunk: dict, bonus: float) -> float:
    if not bonus:
        return 0.0
    return bonus if spans(chunk.get("text", ""), require_context=True) else 0.0


def _cached_scores(path, n: int):
    """Scores from the cache, or None to recompute.

    numpy is NOT a core dependency - it arrives with the optional `rag` extra - and the
    cache is only an optimisation, so a missing numpy disables caching instead of breaking
    reranking. Importing it at the top of rerank() made the whole stage raise in a core-only
    install, which is what pyproject's "the stages switch themselves off" promises not to do.
    """
    if path is None or not path.exists():
        return None
    try:
        import numpy as np
        scores = np.load(path).tolist()
    except Exception:
        return None
    if len(scores) != n:               # a hash collision, or a short write
        return None
    return scores


def _store_scores(path, scores) -> None:
    if path is None:
        return
    try:
        import numpy as np
        np.save(path, np.asarray(scores, dtype="float32"))
    except Exception:
        pass                           # no numpy, or a cache that cannot be written


def rerank(query: str, candidates: list[dict], k: int, *, model: str | None = None,
           span_bonus: float | None = None) -> list[tuple[dict, float]]:
    """Reorder `candidates` by a cross-encoder and return the best `k`.

    The pool handed in is deliberately larger than `k`: a passage the dense arm ranked 30th
    can only reach the top-k if it is in the pool at all (results/rerank_wiring.md).

    `span_bonus` adds SPAN_BONUS to a passage that states a residue range. The cache stores the
    model's RAW scores, before the bonus, so changing the bonus does not invalidate it.
    """
    if not candidates:
        return []
    name = model or RERANK_MODEL
    span_bonus = SPAN_BONUS if span_bonus is None else span_bonus
    texts = [c["text"] for c in candidates]
    path = _rerank_cache_path(name, query, texts)
    scores = _cached_scores(path, len(texts))
    if scores is None:
        scores = list(_reranker(name).rerank(query, texts))
        _store_scores(path, scores)
    adjusted = [float(sc) + _span_bonus(c, span_bonus) for c, sc in zip(candidates, scores)]
    paired = sorted(zip(candidates, adjusted), key=lambda x: -x[1])
    return [(c, float(sc)) for c, sc in paired[:k]]


# --- stage 6: generate, citing only what was retrieved --------------------------------------
GENERATE_PROMPT = (
    "You are reading PubMed passages to answer one question about a protein-protein "
    "interface.\n"
    "Rules you must follow exactly:\n"
    "1. Use ONLY the passages below. If they do not answer the question, say so.\n"
    "2. Every factual sentence must end with a citation in the form [PMID:12345678], taken "
    "from the passage it came from. Do not cite a PMID that is not listed below.\n"
    "3. Give the binding region as the passages give it. If they give residue numbers, "
    "repeat those numbers; if they only name a domain, name the domain and do not invent "
    "numbers.\n"
    "Answer as JSON with keys \"claim\" (one or two sentences, with citations), "
    "\"region\" (the residue range as \"start-end\", or \"\" if the passages give none), "
    "\"domain\" (the domain name, or \"\"), and \"pmids\" (the PMIDs you cited).\n\n"
    "Question: {question}\n\nPassages:\n{passages}"
)
CITATION = re.compile(r"\[?PMID[:\s]*([0-9]{4,9})\]?", re.I)
SPAN = re.compile(r"(?<!\d)(\d{1,4})\s*(?:-|–|—|to)\s*(\d{1,4})(?!\d)")
# The same range, but only where the text says it is a residue range. Three forms, all found
# in this corpus; the second and third were added after the first pass reported real residue
# ranges as "no residue context" (see results/retrieval_diagnosis.md).
RESIDUE_SPAN = re.compile(
    r"(?:"
    # "residues 15-29", "amino acids 1-101", "aa 51-131", "positions 25 to 51"
    r"(?:residues?|amino\s+acids?|\baa\b|\bres\.?\b|positions?)\s*"
    r"(?:\(|\[)?\s*(?:[A-Za-z]{1,3})?\s*(?<!\d)(\d{1,4})\s*(?:-|–|—|to)\s*"
    r"(?:[A-Za-z]{1,3})?\s*(\d{1,4})(?!\d)"
    r"|"
    # "Raf55-132", "p21(141-160)" - a protein name with the range attached, no space
    r"(?<![\d\s])[A-Za-z]{2,10}\(?(?<!\d)(\d{1,4})\s*(?:-|–|—)\s*(\d{1,4})(?!\d)"
    r"|"
    # "1-130 of raf-1" - the range first, the protein right after
    r"(?<!\d)(\d{1,4})\s*(?:-|–|—|to)\s*(\d{1,4})(?!\d)\s+of\s+[A-Za-z]"
    r")", re.I)
# Deliberately NOT matched, after trying: "p21(141-160)", where the name itself contains
# digits. A rule for it also matched "IC50(20-30) nM", a concentration. A false positive
# corrupts the labels - that was defect 1 - while a false negative only makes recall a
# lower bound, so the trade goes this way. "95-CCAVFRL-101", a range written around the
# sequence itself, is missed for the same reason.


def format_passages(chunks: list[dict]) -> str:
    return "\n\n".join(f"[PMID:{c['pmid']}] ({c.get('year') or 'year unknown'}) {c['text']}"
                       for c in chunks)


def cited_pmids(text: str) -> list[str]:
    return sorted({m.group(1) for m in CITATION.finditer(text or "")})


def verify_citations(answer: dict, retrieved: list[dict]) -> dict:
    """Every PMID the answer cites must be one that was actually handed to it."""
    allowed = {c["pmid"] for c in retrieved}
    claimed = set(cited_pmids(json.dumps(answer, ensure_ascii=False)))
    unsupported = sorted(claimed - allowed)
    return {"cited": sorted(claimed), "allowed": sorted(allowed),
            "unsupported_citations": unsupported,
            "all_citations_verified": not unsupported and bool(claimed)}


def spans(text: str, *, require_context: bool = False) -> set[tuple[int, int]]:
    """Number ranges written in the text, as (start, end) with start <= end.

    `require_context=True` keeps only ranges introduced as residues ("residues 15-29",
    "amino acids 1-101", "aa 51-131", "positions 25 to 51"). Without it any range matches,
    including percentages, concentrations, time courses and cohort sizes.

    The two settings are not interchangeable and the asymmetry is deliberate:
      * a CLAIM is read loosely, so "the interface spans 25-104" still counts as a claim
        to be checked - reading claims strictly would hide hallucinations;
      * SUPPORT is read strictly, so "45-50% of CRC" cannot support a residue claim -
        reading support loosely lets noise vouch for an answer.
    `results/retrieval_diagnosis.md` measures what each reading does to the labels, and its
    attribution table shows how much of the original recall figures the labelling actually
    explains - which is less than the first draft of that report claimed.
    """
    pattern = RESIDUE_SPAN if require_context else SPAN
    found = set()
    for m in pattern.finditer(text or ""):
        pairs = [g for g in m.groups() if g is not None]
        if len(pairs) < 2:
            continue
        a, b = int(pairs[0]), int(pairs[1])
        if 0 < a <= b <= 5000:
            found.add((a, b))
    return found


def relevant_ids(chunks: list[dict], reference_spans, *, require_context: bool = True,
                 width_cap: float | None = 2.0) -> list[str]:
    """Passages that count as relevant to an interface question, by residue spans alone.

    One definition, used by both `scripts/run_rag_eval.py` and
    `scripts/diagnose_retrieval.py`, because two copies of a labelling rule drift apart and
    this one had already produced a measurement that was wrong in two ways:

      * `require_context` - the range must be introduced as residues. Without it a journal
        page range ("Cell 74, 205-214") labelled a passage relevant; that one is a real
        audited label, listed in `results/retrieval_diagnosis.md`. ("45-50% of CRC" is an
        illustrative example of the same failure, pinned in
        tests/test_r1_retrieval_fix.py - not something this corpus produced.)
      * `width_cap` - a range more than N times wider than the reference interface is a
        construct boundary, not an interface: "residues 1-147 of raf-1" overlaps the 21-56
        effector region arithmetically while saying nothing about it.

    Both are lower-bound rules: a passage naming the right region in words and no numbers
    counts as not relevant.
    """
    spans_ref = [tuple(s) for s in reference_spans]
    out = []
    for chunk in chunks:
        for a, b in spans(chunk["text"], require_context=require_context):
            overlapping = [(lo, hi) for lo, hi in spans_ref if a <= hi and lo <= b]
            if not overlapping:
                continue
            if width_cap is not None:
                widest = max(hi - lo + 1 for lo, hi in overlapping)
                if (b - a + 1) > width_cap * widest:
                    continue
            out.append(chunk["id"])
            break
    return out


def score_answer(answer: dict, retrieved: list[dict]) -> dict:
    """Count the two hallucination kinds separately, mechanically.

    EXTRINSIC: the answer states a residue span that appears in no retrieved passage, or
    cites a PMID it was never given. Nothing in what it read supports it.
    INTRINSIC: the passages the answer cites DO state spans, and the answer states a
    different one. The source was there and was contradicted.

    This is a proxy, not adjudication: it checks residue spans and citations, which is what
    can be checked without a human. Prose that misdescribes a passage without naming a
    different span is not caught, and `docs/rag_pipeline.md` says so.
    """
    text = " ".join(str(answer.get(k, "")) for k in ("claim", "region", "domain"))
    answer_spans = spans(text)
    citations = verify_citations(answer, retrieved)
    by_pmid: dict[str, set] = {}
    for chunk in retrieved:
        by_pmid.setdefault(chunk["pmid"], set()).update(
            spans(chunk["text"], require_context=True))
    all_spans = {s for v in by_pmid.values() for s in v}
    cited_spans = {s for p in citations["cited"] for s in by_pmid.get(p, set())}

    extrinsic = sorted(s for s in answer_spans if s not in all_spans)
    intrinsic = sorted(s for s in answer_spans
                       if s not in cited_spans and cited_spans and s in all_spans)
    return {
        "answer_spans": sorted(answer_spans),
        "retrieved_spans": sorted(all_spans),
        "cited_spans": sorted(cited_spans),
        "extrinsic_spans": extrinsic,
        "intrinsic_spans": intrinsic,
        "extrinsic_hallucination": bool(extrinsic) or bool(citations["unsupported_citations"]),
        "intrinsic_hallucination": bool(intrinsic),
        "citations": citations,
    }


# --- the pipeline ----------------------------------------------------------------------------
def retrieve(chunks: list[dict], question: str, config: RagConfig) -> dict:
    """Stages 3-5. Returns the top-k plus each arm's own ranking, so a stage can be scored
    on its own."""
    notes: list[str] = []
    have = available()
    if config.sections:
        kept = [c for c in chunks if c.get("section", "abstract") in config.sections]
        notes.append(f"section filter {sorted(config.sections)}: "
                     f"{len(kept)}/{len(chunks)} passages searched")
        chunks = kept
    vector_ranked: list[tuple[dict, float]] = []
    use_vector = config.use_vector
    if use_vector and not (have["fastembed"] and have["faiss"]):
        use_vector = False
        notes.append("vector retrieval off: fastembed/faiss not installed")
    if use_vector:
        try:
            vector_ranked = VectorStore(chunks, model=config.embed_model,
                                        query_prefix=config.query_prefix
                                        ).search(question, config.candidates,
                                                 section_weights=config.section_weights)
        except Exception as exc:
            vector_ranked = []
            notes.append(f"vector retrieval failed, keyword only: {type(exc).__name__}")

    keyword_ranked = keyword_search(chunks, question, config.candidates) \
        if config.use_keyword else []
    if not config.use_keyword:
        notes.append("keyword retrieval off")

    arms = [r for r in (vector_ranked, keyword_ranked) if r]
    fused = fuse(*arms) if len(arms) > 1 else (arms[0] if arms else [])
    candidates = [c for c, _ in fused][:config.candidates]

    before = [c["id"] for c in candidates[:config.top_k]]
    reranked: list[tuple[dict, float]] = []
    use_rerank = config.use_rerank and bool(candidates)
    if use_rerank and not have["fastembed"]:
        use_rerank = False
        notes.append("rerank off: fastembed not installed")
    if use_rerank:
        try:
            reranked = rerank(question, candidates, config.top_k,
                              model=config.rerank_model, span_bonus=config.span_bonus)
        except Exception as exc:
            reranked = []
            notes.append(f"rerank failed, fused order kept: {type(exc).__name__}")

    top = [c for c, _ in reranked] if reranked else candidates[:config.top_k]
    return {
        "top_k": top,
        "top_k_ids_before_rerank": before,
        "top_k_ids_after_rerank": [c["id"] for c in top],
        "rerank_changed_top_k": before != [c["id"] for c in top],
        "vector_ranked_ids": [c["id"] for c, _ in vector_ranked],
        "keyword_ranked_ids": [c["id"] for c, _ in keyword_ranked],
        "n_candidates": len(candidates),
        "stages": {"vector": use_vector, "keyword": bool(config.use_keyword),
                   "rerank": bool(reranked)},
        "notes": notes,
    }


def recall_at_k(ranked_ids: list[str], relevant_ids, k: int) -> float | None:
    """Share of the relevant passages found in the first k of one arm's ranking."""
    relevant = {str(r) for r in relevant_ids}
    if not relevant:
        return None
    return len({i for i in ranked_ids[:k]} & relevant) / len(relevant)


def answer_question(question: str, chunks: list[dict], config: RagConfig | None = None,
                    client=None) -> dict:
    """The whole pipeline over passages that have already been parsed and chunked."""
    config = config or RagConfig()
    found = retrieve(chunks, question, config)
    top = found["top_k"]
    if not top:
        return {"status": "pending", "real": False,
                "reason": "no passage was retrieved for this question",
                "retrieval": found, "config": config.as_dict()}
    if client is None:
        from .llm_client import make_client
        client = make_client()
    from .llm_client import MODEL
    msg = client.chat.completions.create(
        model=MODEL, temperature=0,
        messages=[{"role": "user", "content": GENERATE_PROMPT.format(
            question=question, passages=format_passages(top))}])
    raw = msg.choices[0].message.content or ""
    try:
        answer = json.loads(re.search(r"\{.*\}", raw, re.S).group(0))
    except Exception:
        answer = {"claim": raw[:500], "region": "", "domain": "", "pmids": []}
    scored = score_answer(answer, top) if config.verify_citations else {}
    out = {"status": "ok", "question": question, "answer": answer,
           "retrieval": {k: v for k, v in found.items() if k != "top_k"},
           "passages": [{"id": c["id"], "pmid": c["pmid"], "year": c["year"]} for c in top],
           "grounding": scored, "config": config.as_dict()}
    if scored.get("citations", {}).get("unsupported_citations"):
        out["flags"] = [f"the answer cited PMIDs it was not given: "
                        f"{', '.join(scored['citations']['unsupported_citations'])}"]
    return out


def build_corpus(pmids, config: RagConfig | None = None) -> tuple[list[dict], list[dict]]:
    """PMIDs -> records -> chunks. Raises net.UpstreamUnavailable if PubMed cannot be reached."""
    config = config or RagConfig()
    records = parse_records(fetch_pubmed_xml(pmids), clean=config.clean)
    return records, chunk_records(records, size=config.chunk_size, overlap=config.chunk_overlap)


def corpus_fingerprint(chunks: list[dict]) -> str:
    """Stable id for a chunk set, so a cached index can be matched to its corpus."""
    h = hashlib.sha256()
    for c in sorted(chunks, key=lambda x: x["id"]):
        h.update(c["id"].encode()); h.update(c["text"].encode())
    return h.hexdigest()[:16]
