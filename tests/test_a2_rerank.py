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
    monkeypatch.setattr(rag, "_reranker", lambda: fake)
    out = rag.rerank("q", _chunks(3), k=3)
    assert [c["id"] for c, _ in out] == ["p1", "p2", "p0"]
    assert [s for _, s in out] == [9.0, 0.5, 0.1], "scores must come back descending"


def test_negative_scores_are_ordered_the_same_way(monkeypatch):
    """ms-marco cross-encoders emit logits, which are often negative. Sorting must not depend
    on the sign."""
    fake = _FakeCrossEncoder([-8.0, -1.0, -4.0])
    monkeypatch.setattr(rag, "_reranker", lambda: fake)
    assert [c["id"] for c, _ in rag.rerank("q", _chunks(3), k=3)] == ["p1", "p2", "p0"]


def test_the_query_is_passed_as_the_query_and_documents_as_documents(monkeypatch):
    fake = _FakeCrossEncoder([1.0, 2.0])
    monkeypatch.setattr(rag, "_reranker", lambda: fake)
    rag.rerank("the question", _chunks(2), k=2)
    assert fake.calls[0]["query"] == "the question"
    assert fake.calls[0]["documents"] == ["passage 0", "passage 1"]


def test_only_k_candidates_are_returned_and_they_are_the_top_k(monkeypatch):
    fake = _FakeCrossEncoder([1.0, 5.0, 3.0, 2.0])
    monkeypatch.setattr(rag, "_reranker", lambda: fake)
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
                        lambda: (_ for _ in ()).throw(AssertionError("must not be called")))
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
