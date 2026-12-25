"""The three defects behind recall@5 = 0.00 (see results/retrieval_diagnosis.md)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from agent import rag  # noqa: E402


# --- defect 1: any number range counted as a residue range -----------------------------------
@pytest.mark.parametrize("text,expected", [
    ("P53 mutations are detected in 45-50% of CRC", set()),          # a percentage
    ("cells were treated for 24-48 h", set()),                       # a time course
    ("enrolled 120-150 patients", set()),                            # a cohort
    ("the MDM2 amino-terminal domain (amino acids 1-101)", {(1, 101)}),
    ("residues 15-29 of p53", {(15, 29)}),
    ("the crystal structure of residues 1-290 of UL44", {(1, 290)}),
    ("uniformly labeled versions of Raf55-132 were studied", {(55, 132)}),   # name attached
    ("1-130 of raf-1) was about 10-fold weaker", {(1, 130)}),                # range first
    ("[Vojtek, A. B., & Cooper, J. A. (1993) Cell 74, 205-214]", set()),     # a page range
    ("aa 51-131 of RAF1", {(51, 131)}),
    ("positions 25 to 51", {(25, 51)}),
])
def test_residue_context_separates_residue_ranges_from_any_number_range(text, expected):
    assert rag.spans(text, require_context=True) == expected


def test_the_loose_reading_is_still_available_and_still_loose():
    """Claims are read loosely on purpose: a claim phrased without the word 'residues' is
    still a claim to be checked."""
    assert rag.spans("the interface spans 25-104") == {(25, 104)}
    assert rag.spans("the interface spans 25-104", require_context=True) == set()


def test_support_is_read_strictly_so_a_percentage_cannot_vouch_for_a_residue_claim():
    answer = {"status": "ok", "region": "residues 25-104", "pmids": ["1"],
              "answer": "The interface is residues 25-104 [PMID 1]."}
    retrieved = [{"id": "1#0", "pmid": "1",
                  "text": "P53 mutations are detected in 25-104% of nothing in particular."}]
    scored = rag.score_answer(answer, retrieved)
    assert scored["retrieved_spans"] == [], "a percentage is not a residue span"
    assert scored["extrinsic_hallucination"] is True, "so the claim is unsupported"


def test_a_real_residue_span_in_a_passage_does_support_the_same_claim():
    answer = {"status": "ok", "region": "residues 1-101", "pmids": ["1"],
              "answer": "It binds through residues 1-101 [PMID 1]."}
    retrieved = [{"id": "1#0", "pmid": "1",
                  "text": "binds the MDM2 amino-terminal domain (amino acids 1-101)."}]
    scored = rag.score_answer(answer, retrieved)
    assert scored["retrieved_spans"] == [(1, 101)]
    assert scored["extrinsic_hallucination"] is False
    assert scored["intrinsic_hallucination"] is False


# --- defect 2: the corpus was fetched newest-first --------------------------------------------
def test_search_pubmed_asks_pubmed_to_sort_by_relevance(monkeypatch):
    seen = []

    def fake_get(url):
        seen.append(url)
        return '{"esearchresult": {"idlist": []}}'

    monkeypatch.setattr("agent.literature._get", fake_get)
    from agent import literature
    literature.search_pubmed("MDM2 p53 interface", retmax=8)
    assert "sort=relevance" in seen[0]


def test_the_sort_can_be_turned_off_for_a_caller_that_wants_pubmed_s_own_order(monkeypatch):
    seen = []
    monkeypatch.setattr("agent.literature._get",
                        lambda url: (seen.append(url), '{"esearchresult": {"idlist": []}}')[1])
    from agent import literature
    literature.search_pubmed("MDM2 p53 interface", retmax=8, sort="")
    assert "sort=" not in seen[0]


# --- defect 3: the query was embedded without the model's instruction -------------------------
def test_the_query_prefix_is_applied_to_queries_only_and_only_for_bge(monkeypatch):
    captured = []

    class FakeEmbedder:
        def embed(self, texts):
            captured.append(list(texts))
            return [[1.0, 0.0] for _ in texts]

    monkeypatch.setattr(rag, "_embedder", lambda model=None: FakeEmbedder())
    # Named explicitly rather than taken from the default: the default is now MiniLM, which is
    # symmetric, and this test is about bge's asymmetry.
    bge = "BAAI/bge-small-en-v1.5"
    rag.embed(["a passage"], model=bge)
    rag.embed(["a question"], query=True, model=bge)
    rag.embed(["a question"], query=True, query_prefix=False, model=bge)
    rag.embed(["a question"], query=True, model="sentence-transformers/all-MiniLM-L6-v2")
    assert captured[0] == ["a passage"], "passages are embedded bare"
    assert captured[1] == [rag.QUERY_PREFIX + "a question"]
    assert captured[2] == ["a question"], "the prefix has its own switch"
    assert captured[3] == ["a question"], "only bge is trained with this instruction"


def test_the_default_model_does_not_get_bges_instruction_prefix(monkeypatch):
    """The default was switched to a symmetric model; the prefix must follow the model, not
    stay switched on out of habit."""
    captured = []

    class FakeEmbedder:
        def embed(self, texts):
            captured.append(list(texts))
            return [[1.0, 0.0] for _ in texts]

    monkeypatch.setattr(rag, "_embedder", lambda model=None: FakeEmbedder())
    rag.embed(["a question"], query=True)
    assert captured[0] == ["a question"]
    assert not rag.EMBED_MODEL.startswith("BAAI/bge")


def test_embedders_are_cached_per_model_not_globally(monkeypatch):
    built = []

    class FakeTextEmbedding:
        def __init__(self, name):
            built.append(name)

    import types
    monkeypatch.setitem(sys.modules, "fastembed",
                        types.SimpleNamespace(TextEmbedding=FakeTextEmbedding))
    monkeypatch.setattr(rag, "_MODELS", {})
    rag._embedder()
    rag._embedder()
    rag._embedder("BAAI/bge-small-en-v1.5")
    assert built == [rag.EMBED_MODEL, "BAAI/bge-small-en-v1.5"]


# --- the fixed relevance rule -----------------------------------------------------------------
def test_the_width_cap_drops_a_whole_construct_standing_in_for_an_interface():
    """A construct boundary overlaps a narrow interface arithmetically while saying nothing
    about it: "residues 1-147 of raf-1" against the 21-56 effector region is the real case
    this rule removed (results/retrieval_diagnosis.md)."""
    import diagnose_retrieval as diag
    chunks = [{"id": "a#0", "text": "GST fusion of residues 1-147 of raf-1 bound Ras"},
              {"id": "b#0", "text": "binds through residues 30-50 of HRAS"}]
    spans = [(21, 56)]                                    # width 36; 1-147 is 4x wider
    assert diag.label(chunks, spans, require_context=True, width_cap=None) == ["a#0", "b#0"]
    assert diag.label(chunks, spans, require_context=True, width_cap=2.0) == ["b#0"]


def test_the_width_cap_is_relative_to_the_reference_not_an_absolute_width():
    """A wide reference interface legitimately admits a wide passage span."""
    import diagnose_retrieval as diag
    chunks = [{"id": "a#0", "text": "the structure of residues 1-290 of UL44"}]
    assert diag.label(chunks, [(27, 255)], require_context=True, width_cap=2.0) == ["a#0"]
    assert diag.label(chunks, [(27, 60)], require_context=True, width_cap=2.0) == []


def test_the_label_rule_still_drops_a_percentage():
    import diagnose_retrieval as diag
    chunks = [{"id": "a#0", "text": "detected in 45-50% of CRC"}]
    assert diag.label(chunks, [(25, 104)], require_context=False, width_cap=None) == ["a#0"]
    assert diag.label(chunks, [(25, 104)], require_context=True, width_cap=2.0) == []


def test_the_eval_script_can_actually_run_its_live_path(monkeypatch):
    """It could not: `corpus_fingerprint` was referenced and never computed, so every live
    run raised NameError and only --render-only worked."""
    import run_rag_eval as ev
    chunks = [{"id": "1#0", "pmid": "1", "year": "2001", "publication_types": [],
               "text": "binds through residues 30-50 of HRAS"}]
    monkeypatch.setattr(ev.rag, "build_corpus", lambda pmids, config: ([], chunks))
    questions = [{"case": "x", "question": "Which residues?", "pmids": ["1"],
                  "reference_spans": [[21, 56]], "reference_source": "test"}]
    out = ev.evaluate(questions, generate_for=())
    row = out["runs"][0]["per_question"][0]
    assert row["status"] == "ok"
    assert row["corpus_fingerprint"] == ev.rag.corpus_fingerprint(chunks)
    assert row["n_relevant_passages"] == 1


def test_the_eval_records_the_spans_behind_an_extrinsic_flag(monkeypatch):
    """A flag says an answer was unsupported; the spans say whether it invented a region or
    moved a retrieved one by one residue, which are different failures."""
    import run_rag_eval as ev
    chunks = [{"id": "1#0", "pmid": "1", "year": "2001", "publication_types": [],
               "text": "binds the MDM2 amino-terminal domain (amino acids 1-101)"}]
    monkeypatch.setattr(ev.rag, "build_corpus", lambda pmids, config: ([], chunks))

    class FakeClient:
        class chat:
            class completions:
                @staticmethod
                def create(**kwargs):
                    import types
                    body = ('{"region": "1-100", "domain": "N-terminal domain", '
                            '"pmids": ["1"], "answer": "Residues 1-100 [PMID 1]."}')
                    return types.SimpleNamespace(
                        choices=[types.SimpleNamespace(
                            message=types.SimpleNamespace(content=body))],
                        usage=types.SimpleNamespace(prompt_tokens=1, completion_tokens=1))

    # The question deliberately carries the passage's own keywords (MDM2, residues, bind).
    # What this test checks is the span bookkeeping in score_answer - which spans the answer
    # states, which the passages support, and which are therefore extrinsic - not how good
    # the retrieval is at finding a passage. With the bare "Which residues?" it used before,
    # nothing but the vector arm could retrieve this chunk, so the test silently required a
    # downloaded embedding model; CLAUDE.md requires `pytest -q` to pass offline, and on CI
    # the download is blocked by the suite's own network guard, so the chunk was never
    # retrieved and every span came back empty. The keyword arm can find it now, and the
    # assertions below are unchanged.
    questions = [{"case": "mdm2_p53", "question": "Which MDM2 residues does p53 bind?",
                  "pmids": ["1"],
                  "reference_spans": [[25, 104]], "reference_source": "test"}]
    out = ev.evaluate(questions, generate_for=("full",), client=FakeClient())
    gen = out["runs"][0]["per_question"][0]["generation"]
    assert gen["answer_spans"] == [[1, 100]]
    assert gen["retrieved_spans"] == [[1, 101]], "read strictly, from the residue context"
    assert gen["extrinsic_spans"] == [[1, 100]]
    assert gen["extrinsic_hallucination"] is True, "1-100 is not 1-101"


# --- the leak filter under the new search order ----------------------------------------------
def test_the_leak_filter_still_runs_on_the_relevance_sorted_search(monkeypatch):
    """Relevance order with 25 abstracts pulls in older structural papers, which is exactly
    where a pair's own complex papers live. The filter must be applied on that path too."""
    from agent import literature
    held_out = {"11111111", "22222222"}
    seen_urls = []

    def fake_get(url):
        seen_urls.append(url)
        if "esearch" in url:
            # PubMed returns the held-out papers among the hits.
            return ('{"esearchresult": {"idlist": ["11111111", "33333333", "22222222", '
                    '"44444444", "55555555"]}}')
        return "abstract text"

    monkeypatch.setattr(literature, "_get", fake_get)
    ids, _abstracts = literature.search_pubmed("MDM2 p53 interface", retmax=3,
                                               exclude_pmids=held_out)
    assert "sort=relevance" in seen_urls[0]
    assert set(ids).isdisjoint(held_out), "a held-out PMID reached the agent"
    assert ids == ["33333333", "44444444", "55555555"]
    assert all(pmid not in seen_urls[-1] for pmid in held_out), \
        "a held-out PMID must not even be fetched"


def test_a_larger_retmax_does_not_let_a_held_out_paper_through(monkeypatch):
    """The filter fetches extra hits to make up the count; the extras must be filtered too."""
    from agent import literature
    held_out = {f"{i}" * 8 for i in range(1, 5)}
    monkeypatch.setattr(literature, "_get", lambda url: (
        '{"esearchresult": {"idlist": ' +
        str([f"{i}" * 8 for i in range(1, 10)]).replace("'", '"') + '}}'
        if "esearch" in url else "abstract text"))
    ids, _ = literature.search_pubmed("q", retmax=25, exclude_pmids=held_out)
    assert set(ids).isdisjoint(held_out)


def test_the_diagnosis_builds_its_corpora_through_the_leak_filter(monkeypatch):
    """Both corpora in the attribution table, not just the current one."""
    import diagnose_retrieval as diag
    from agent import cases
    calls = []
    monkeypatch.setattr(diag, "search_pubmed",
                        lambda query, retmax, exclude_pmids, sort: (
                            calls.append({"retmax": retmax, "sort": sort,
                                          "excluded": set(exclude_pmids)}), ([], ""))[1])
    monkeypatch.setattr(diag.rag, "build_corpus", lambda pmids, config: ([], []))
    case = cases.load_benchmark()[0]
    for _name, params in diag.CORPORA:
        diag.corpus_for(case, **params)
    assert [c["sort"] for c in calls] == ["", "relevance"]
    assert [c["retmax"] for c in calls] == [8, 25]
    expected = set(diag.leakage.co_complex_pmids(case))
    assert expected, "this benchmark case should have held-out papers"
    assert all(c["excluded"] == expected for c in calls), \
        "every corpus must be built with the pair's own complex papers excluded"
