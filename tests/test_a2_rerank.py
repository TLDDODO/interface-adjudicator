"""A2: the cross-encoder's wiring, pinned.

A reranker that lowers recall is usually a wiring bug: scores sorted ascending, the pair
given as (document, query) instead of (query, document), or a bi-encoder used where a
cross-encoder is needed. Each is checked here rather than assumed.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent import rag  # noqa: E402


class _FakeCrossEncoder:
    """Records how it was called and scores by position, so ordering is observable."""

    def __init__(self, scores):
        self.scores, self.calls = scores, []

    def rerank(self, query, documents):
        self.calls.append({"query": query, "documents": list(documents)})
        return list(self.scores)


def _chunks(n):
    return [{"id": f"p{i}", "text": f"passage {i}"} for i in range(n)]


def test_the_highest_scoring_candidate_comes_first(monkeypatch):
    """Ascending order is the classic sign error: it puts the worst candidate at rank 1."""
    fake = _FakeCrossEncoder([0.1, 9.0, 0.5])
    monkeypatch.setattr(rag, "_reranker", lambda name=None: fake)
    out = rag.rerank("q", _chunks(3), k=3)
    assert [c["id"] for c, _ in out] == ["p1", "p2", "p0"]
    assert [s for _, s in out] == [9.0, 0.5, 0.1], "scores must come back descending"


def test_negative_scores_are_ordered_the_same_way(monkeypatch):
    """ms-marco cross-encoders emit logits, which are often negative. Sorting must not depend
    on the sign."""
    fake = _FakeCrossEncoder([-8.0, -1.0, -4.0])
    monkeypatch.setattr(rag, "_reranker", lambda name=None: fake)
    assert [c["id"] for c, _ in rag.rerank("q", _chunks(3), k=3)] == ["p1", "p2", "p0"]


def test_the_query_is_passed_as_the_query_and_documents_as_documents(monkeypatch):
    fake = _FakeCrossEncoder([1.0, 2.0])
    monkeypatch.setattr(rag, "_reranker", lambda name=None: fake)
    rag.rerank("the question", _chunks(2), k=2)
    assert fake.calls[0]["query"] == "the question"
    assert fake.calls[0]["documents"] == ["passage 0", "passage 1"]


def test_only_k_candidates_are_returned_and_they_are_the_top_k(monkeypatch):
    fake = _FakeCrossEncoder([1.0, 5.0, 3.0, 2.0])
    monkeypatch.setattr(rag, "_reranker", lambda name=None: fake)
    out = rag.rerank("q", _chunks(4), k=2)
    assert [c["id"] for c, _ in out] == ["p1", "p2"]


def test_the_configured_model_is_a_cross_encoder_reranker():
    """A bi-encoder here would score every pair almost identically and shuffle the ranking."""
    assert "ms-marco" in rag.RERANK_MODEL, rag.RERANK_MODEL
    import inspect
    src = inspect.getsource(rag._reranker)
    assert "TextCrossEncoder" in src, "the reranker must be a cross-encoder, not an embedder"


def test_an_empty_candidate_list_is_not_sent_to_the_model(monkeypatch):
    monkeypatch.setattr(rag, "_reranker",
                        lambda name=None: (_ for _ in ()).throw(
                            AssertionError("must not be called")))
    assert rag.rerank("q", [], k=5) == []


@pytest.mark.live
def test_the_real_cross_encoder_promotes_the_passage_that_answers_the_question():
    """The end-to-end check behind the numbers in results/retrieval_v2.md: given one passage
    that states interface residues and several that do not, the reranker must put it first."""
    answering = {"id": "gold", "text": "MDM2 binds p53 through residues 25-104 of its "
                                      "N-terminal domain, forming a hydrophobic cleft."}
    others = [{"id": f"d{i}", "text": t} for i, t in enumerate([
        "Nutlin-3 is a small-molecule inhibitor evaluated in clinical trials.",
        "Cell lines were cultured in DMEM with 10% fetal bovine serum.",
        "Statistical significance was assessed by two-tailed Student t-test.",
    ])]
    out = rag.rerank("Which residues of MDM2 form its interface with p53?",
                     others + [answering], k=4)
    assert out[0][0]["id"] == "gold", [(c["id"], s) for c, s in out]
    assert out[0][1] > out[1][1]


# --- the rerank score cache -------------------------------------------------------------
def _cached_fake(calls):
    class F:
        def rerank(self, query, texts):
            calls.append((query, tuple(texts)))
            return [float(len(t)) for t in texts]
    return F()


def _cache_chunks(n=3):
    return [{"id": f"p#{i}", "text": "x" * (i + 1)} for i in range(n)]


def test_scores_are_cached_and_the_model_is_not_called_twice(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(rag, "RERANK_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(rag, "_reranker", lambda name=None: _cached_fake(calls))
    first = rag.rerank("q", _cache_chunks(), k=2)
    second = rag.rerank("q", _cache_chunks(), k=2)
    assert len(calls) == 1, "the second call should have been served from the cache"
    assert [c["id"] for c, _ in first] == [c["id"] for c, _ in second]


def test_the_cache_key_covers_the_rerank_model_name(monkeypatch, tmp_path):
    """The point of the key: scores from one reranker must never be served for another."""
    monkeypatch.setattr(rag, "RERANK_CACHE_DIR", str(tmp_path))
    a = rag._rerank_cache_path("Xenova/ms-marco-MiniLM-L-6-v2", "q", ["one", "two"])
    b = rag._rerank_cache_path("some/other-reranker", "q", ["one", "two"])
    assert a != b


def test_the_cache_key_covers_the_query_and_the_texts(monkeypatch, tmp_path):
    """A cross-encoder scores (query, passage) pairs, so unlike an embedding batch the query
    is part of what was computed."""
    monkeypatch.setattr(rag, "RERANK_CACHE_DIR", str(tmp_path))
    m = rag.RERANK_MODEL
    base = rag._rerank_cache_path(m, "q", ["one", "two"])
    assert base != rag._rerank_cache_path(m, "other question", ["one", "two"])
    assert base != rag._rerank_cache_path(m, "q", ["one", "three"])
    assert base != rag._rerank_cache_path(m, "q", ["two", "one"]), "order is part of the batch"


def test_caching_is_off_unless_a_directory_is_set(monkeypatch):
    monkeypatch.setattr(rag, "RERANK_CACHE_DIR", None)
    assert rag._rerank_cache_path(rag.RERANK_MODEL, "q", ["one"]) is None


def test_a_corrupt_cache_entry_falls_back_to_the_model(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(rag, "RERANK_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(rag, "_reranker", lambda name=None: _cached_fake(calls))
    path = rag._rerank_cache_path(rag.RERANK_MODEL, "q", [c["text"] for c in _cache_chunks()])
    path.write_bytes(b"not a numpy file")
    assert len(rag.rerank("q", _cache_chunks(), k=3)) == 3
    assert len(calls) == 1, "a corrupt entry must be recomputed, not raised on"


def test_a_cache_entry_of_the_wrong_length_is_not_used(monkeypatch, tmp_path):
    """A short write or a hash collision must not silently pair the wrong scores."""
    import numpy as np
    calls = []
    monkeypatch.setattr(rag, "RERANK_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(rag, "_reranker", lambda name=None: _cached_fake(calls))
    path = rag._rerank_cache_path(rag.RERANK_MODEL, "q", [c["text"] for c in _cache_chunks()])
    np.save(path, np.asarray([1.0], dtype="float32"))
    assert len(rag.rerank("q", _cache_chunks(), k=3)) == 3
    assert len(calls) == 1


def test_the_defaults_are_recorded_as_measured(monkeypatch):
    """Both defaults carry their measurement in the source, including the pool, whose answer
    changed when top_k did: useless at k=5, worth 0.667 -> 0.750 at k=20. Keeping both
    measurements cited stops either being re-tried as though untested, or reverted as though
    the earlier result still applied."""
    monkeypatch.delenv("RAG_CANDIDATES", raising=False)
    monkeypatch.delenv("RAG_TOP_K", raising=False)
    cfg = rag.RagConfig()
    assert cfg.top_k == 20
    assert cfg.candidates == 50
    assert cfg.candidates > cfg.top_k, \
        "a pool equal to top_k leaves the reranker nothing to promote from"
    src = Path(rag.__file__).read_text(encoding="utf-8")
    assert "retrieval_depth.md" in src and "topk_sweep.md" in src
