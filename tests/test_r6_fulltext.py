"""Europe PMC full text: the leak filter, and the chunking it needs."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent import cases, leakage, literature, rag  # noqa: E402


def _hit(pmid, pmcid="PMC1", oa="Y", abstract="an abstract"):
    return {"pmid": pmid, "pmcid": pmcid, "isOpenAccess": oa, "title": f"paper {pmid}",
            "abstractText": abstract}


# --- the red line: the pair's own complex papers must stay blocked ---------------------------
def test_a_held_out_paper_is_never_returned_and_its_full_text_never_fetched(monkeypatch):
    held_out = {"11111111", "22222222"}
    fetched = []
    monkeypatch.setattr(literature, "_get", lambda url: json.dumps(
        {"resultList": {"result": [_hit("11111111"), _hit("33333333"), _hit("22222222"),
                                   _hit("44444444")]}}))
    monkeypatch.setattr(literature, "fetch_full_text",
                        lambda pmcid, sections=False: fetched.append(pmcid) or [
                            {"section": "results", "text": "residues 10-20 of the body"}])
    ids, records = literature.search_europepmc("q", retmax=4, exclude_pmids=held_out)
    assert set(ids).isdisjoint(held_out)
    assert ids == ["33333333", "44444444"]
    # Two kept papers, so exactly two full texts: a held-out paper's body was never downloaded.
    assert len(fetched) == 2, "a held-out paper's full text was fetched"
    assert all(r["source_kind"] == "full_text" for r in records)


@pytest.mark.parametrize("case_id", [c.id for c in cases.load_benchmark()])
def test_every_benchmark_pair_keeps_its_own_complex_papers_out_of_the_full_text(
        case_id, monkeypatch):
    """The committed co-complex PMIDs are the ground truth's own publications. Full text makes
    the consequence of a leak worse, not better, so the same filter is asserted per pair."""
    case = next(c for c in cases.load_benchmark() if c.id == case_id)
    banned = leakage.co_complex_pmids(case)
    assert banned, "this pair should have co-complex papers to hold out"
    hits = [_hit(p) for p in sorted(banned)[:3]] + [_hit("99999999")]
    monkeypatch.setattr(literature, "_get",
                        lambda url: json.dumps({"resultList": {"result": hits}}))
    monkeypatch.setattr(literature, "fetch_full_text", lambda pmcid, sections=False: [
        {"section": "results", "text": "residues 1-50"}])
    ids, records = literature.search_europepmc("q", retmax=5, exclude_pmids=banned)
    assert set(ids).isdisjoint(banned)
    assert all(r["pmid"] not in banned for r in records)


def test_the_filter_is_applied_before_the_body_is_downloaded(monkeypatch):
    """Ordering matters on its own: filtering after the fetch would still have put the
    held-out paper's text through this process."""
    order = []
    monkeypatch.setattr(literature, "_get", lambda url: (
        order.append("search"),
        json.dumps({"resultList": {"result": [_hit("11111111"), _hit("55555555")]}}))[1])
    monkeypatch.setattr(literature, "fetch_full_text",
                        lambda pmcid, sections=False: order.append("fetch") or [
                            {"section": "results", "text": "body"}])
    literature.search_europepmc("q", retmax=1, exclude_pmids={"11111111"})
    assert order == ["search", "fetch"], "only the kept paper's body should be fetched"


# --- falling back to the abstract ------------------------------------------------------------
def test_a_paper_without_open_access_full_text_falls_back_to_its_abstract(monkeypatch):
    monkeypatch.setattr(literature, "_get", lambda url: json.dumps(
        {"resultList": {"result": [_hit("1", pmcid=None, oa="N", abstract="only an abstract")]}}))
    monkeypatch.setattr(literature, "fetch_full_text", lambda pmcid, sections=False:
                        pytest.fail("must not be called without open access"))
    _ids, records = literature.search_europepmc("q", retmax=1)
    assert records[0]["source_kind"] == "abstract"
    assert records[0]["text"] == "only an abstract"


def test_a_full_text_that_cannot_be_retrieved_degrades_to_the_abstract(monkeypatch):
    monkeypatch.setattr(literature, "_get", lambda url: json.dumps(
        {"resultList": {"result": [_hit("1", abstract="the abstract")]}}))
    monkeypatch.setattr(literature, "fetch_full_text", lambda pmcid, sections=False: None)
    _ids, records = literature.search_europepmc("q", retmax=1)
    assert records[0]["source_kind"] == "abstract" and records[0]["text"] == "the abstract"


def test_a_404_body_is_not_mistaken_for_full_text(monkeypatch):
    """Europe PMC answers a missing full text with a JSON error body, not an HTTP error."""
    monkeypatch.setattr(literature, "_get", lambda url: json.dumps(
        {"status": 404, "error": "Not Found"}))
    assert literature.fetch_full_text("PMC404") is None


# --- what the stripper keeps and drops --------------------------------------------------------
def test_the_reference_list_is_dropped_but_results_are_kept():
    xml = ("<article><front><journal-meta>J</journal-meta></front><body>"
           "<sec><title>Results</title><p>Binding involves residues 15-29 of p53.</p></sec>"
           "</body><back><ref-list><ref>Cell 74, 205-214</ref></ref-list></back></article>")
    text = literature._strip_xml(xml)
    assert "residues 15-29" in text
    assert "205-214" not in text, "a reference page range reads as a residue range"


def test_the_stripper_returns_plain_text_with_collapsed_whitespace():
    xml = "<article><body><p>a\n\n  b</p>\t<p>c</p></body></article>"
    assert literature._strip_xml(xml) == "a b c"


# --- the on-disk embedding cache --------------------------------------------------------------
def test_vectors_are_cached_and_reused(tmp_path, monkeypatch):
    import numpy as np
    monkeypatch.setattr(rag, "EMBED_CACHE_DIR", str(tmp_path))
    calls = []

    class FakeEmbedder:
        def embed(self, texts):
            calls.append(list(texts))
            return [np.ones(4, dtype="float32") * (i + 1) for i, _ in enumerate(texts)]

    monkeypatch.setattr(rag, "_embedder", lambda model=None: FakeEmbedder())
    first = rag.embed(["a", "b"], model="m")
    second = rag.embed(["a", "b"], model="m")
    assert len(calls) == 1, "the second call should have come from the cache"
    assert (first == second).all()


def test_a_different_model_or_text_misses_the_cache(tmp_path, monkeypatch):
    import numpy as np
    monkeypatch.setattr(rag, "EMBED_CACHE_DIR", str(tmp_path))
    calls = []

    class FakeEmbedder:
        def embed(self, texts):
            calls.append(list(texts))
            return [np.ones(4, dtype="float32") for _ in texts]

    monkeypatch.setattr(rag, "_embedder", lambda model=None: FakeEmbedder())
    rag.embed(["a"], model="m1")
    rag.embed(["a"], model="m2")        # different model
    rag.embed(["b"], model="m1")        # different text
    assert len(calls) == 3, "the cache key must cover both the model and the texts"


def test_caching_is_off_unless_a_directory_is_set(monkeypatch):
    monkeypatch.setattr(rag, "EMBED_CACHE_DIR", None)
    assert rag._embed_cache_path("m", ["a"]) is None


# --- A1: the model configuration is part of the cache key ------------------------------------
def test_the_cache_key_covers_the_adapter_not_just_the_model_name(tmp_path, monkeypatch):
    """specter2 with and without its adapter are different encoders under one name; a cache
    keyed on the name alone would serve one configuration's vectors for the other."""
    monkeypatch.setattr(rag, "EMBED_CACHE_DIR", str(tmp_path))
    name = "allenai/specter2_base"
    with_adapter = rag._embed_cache_path(name, ["a"])
    spec = dict(rag.TRANSFORMERS_MODELS[name])
    spec.pop("adapter")
    monkeypatch.setitem(rag.TRANSFORMERS_MODELS, name, spec)
    without_adapter = rag._embed_cache_path(name, ["a"])
    assert with_adapter != without_adapter


def test_specter2_is_configured_with_its_proximity_adapter():
    """The base encoder alone is not SPECTER2. Pinned so it cannot silently regress to base."""
    assert rag.TRANSFORMERS_MODELS["allenai/specter2_base"]["adapter"] == "allenai/specter2"


def test_medcpt_uses_its_two_towers():
    spec = rag.TRANSFORMERS_MODELS["ncbi/MedCPT-Query-Encoder"]
    assert spec["passage_model"] == "ncbi/MedCPT-Article-Encoder"


def test_a_two_tower_model_embeds_passages_with_the_document_encoder(monkeypatch):
    seen = []
    monkeypatch.setattr(rag, "_embedder",
                        lambda model=None: type("E", (), {
                            "embed": lambda self, texts: (seen.append(model),
                                                          [[1.0, 0.0] for _ in texts])[1]})())
    monkeypatch.setattr(rag, "EMBED_CACHE_DIR", None)
    rag.embed(["a passage"], model="ncbi/MedCPT-Query-Encoder")
    rag.embed(["a query"], query=True, model="ncbi/MedCPT-Query-Encoder")
    assert seen == ["ncbi/MedCPT-Article-Encoder", "ncbi/MedCPT-Query-Encoder"]


# --- A3/A4: sections ---------------------------------------------------------------------
JATS = """<article><front><article-meta><abstract><p>An abstract naming residues 1-10.</p>
</abstract></article-meta></front><body>
<sec><title>1. Introduction</title><p>Background prose.</p></sec>
<sec><title>2. Methods</title><p>Cells were grown.</p>
  <sec><title>2.4 Thermodynamics</title><p>A nested methods subsection.</p></sec></sec>
<sec><title>3. Results</title><p>Binding involves residues 15-29.</p>
  <sec><title>3.2 Benchmarking</title><p>A nested results subsection.</p></sec></sec>
<sec><title>4. Discussion</title><p>We discuss it.</p></sec>
<fig><caption><p>Figure 1. Panels 1-4 of the structure.</p></caption></fig>
<table-wrap><caption><p>Table 2, rows 10-20.</p></caption></table-wrap>
</body><back><ref-list><ref>Cell 74, 205-214</ref></ref-list>
<ack><p>Grant 100-200.</p></ack></back></article>"""


def test_sections_are_classified_and_subsections_inherit_their_parent():
    parts = literature.split_sections(JATS)
    got = {p["section"] for p in parts}
    assert got == {"abstract", "introduction", "methods", "results", "discussion"}
    assert "other" not in got, "a nested subsection must inherit its parent section"
    results = " ".join(p["text"] for p in parts if p["section"] == "results")
    assert "residues 15-29" in results and "nested results subsection" in results
    methods = " ".join(p["text"] for p in parts if p["section"] == "methods")
    assert "nested methods subsection" in methods


@pytest.mark.parametrize("junk", ["205-214", "Panels 1-4", "rows 10-20", "Grant 100-200"])
def test_junk_number_ranges_never_reach_the_index(junk):
    """References, figure and table captions and acknowledgements carry number ranges that
    the residue pattern cannot tell from real ones."""
    everything = " ".join(p["text"] for p in literature.split_sections(JATS))
    assert junk not in everything


def test_chunks_carry_the_section_they_came_from():
    records = [{"pmid": "1", "title": "t", "source_kind": "full_text",
                "sections": literature.split_sections(JATS)}]
    chunks = rag.chunk_records(records, size=200, overlap=40)
    assert chunks, "sections should produce chunks"
    assert all("section" in c for c in chunks)
    assert {c["section"] for c in chunks} <= set(literature.SECTIONS)
    assert len({c["id"] for c in chunks}) == len(chunks), "chunk ids must stay unique"


def test_the_section_filter_restricts_what_is_searched():
    chunks = [{"id": "a", "text": "residues 15-29 bind", "section": "results"},
              {"id": "b", "text": "residues 15-29 bind", "section": "introduction"}]
    cfg = rag.RagConfig(sections=("results",), use_vector=False)
    out = rag.retrieve(chunks, "which residues bind?", cfg)
    assert "b" not in out["top_k_ids_after_rerank"]
    assert any("section filter" in n for n in out["notes"])


def test_section_weighting_promotes_a_boosted_section_without_excluding_others(monkeypatch):
    import numpy as np
    chunks = [{"id": "intro", "text": "x", "section": "introduction"},
              {"id": "res", "text": "y", "section": "results"}]
    store = rag.VectorStore.__new__(rag.VectorStore)
    store.chunks, store.model, store.query_prefix = chunks, "m", False

    class FakeIndex:
        d = 2
        def search(self, v, k):                                    # noqa: E301
            return np.array([[0.9, 0.5]]), np.array([[0, 1]])      # intro scores higher

    store.index = FakeIndex()
    monkeypatch.setattr(rag, "embed", lambda *a, **k: np.zeros((1, 2), dtype="float32"))
    plain = [c["id"] for c, _ in store.search("q", 2)]
    assert plain == ["intro", "res"]
    weighted = [c["id"] for c, _ in store.search("q", 2, section_weights={"results": 3.0})]
    assert weighted == ["res", "intro"], "weighting should reorder"
    assert set(weighted) == {"res", "intro"}, "weighting must not drop a section"


def test_section_filtering_and_full_text_are_both_off_by_default():
    """Both were measured and both lost; results/retrieval_v2.md section 3b has the numbers.
    Pinned so a later change cannot quietly turn on a configuration that scored worse."""
    cfg = rag.RagConfig()
    assert cfg.sections is None
    assert cfg.section_weights is None
