"""T7 - the retrieval pipeline: every stage has a switch, and both hallucination kinds are
counted separately. Runs offline: no model is downloaded and no request is made.
"""
import json


from agent import rag

XML = """<?xml version="1.0"?><PubmedArticleSet>
<PubmedArticle><MedlineCitation><PMID>11111111</PMID>
<Article><ArticleTitle>MAD2 binds the N-terminal domain of FAT10</ArticleTitle>
<Abstract><AbstractText Label="BACKGROUND">FAT10 is a ubiquitin-like modifier.</AbstractText>
<AbstractText Label="RESULTS">NMR mapping shows MAD2 contacts residues 6-81 of FAT10.</AbstractText>
</Abstract><PubDate><Year>2014</Year></PubDate>
<PublicationTypeList><PublicationType>Journal Article</PublicationType></PublicationTypeList>
</Article></MedlineCitation></PubmedArticle>
<PubmedArticle><MedlineCitation><PMID>22222222</PMID>
<Article><ArticleTitle>An unrelated kinase study</ArticleTitle>
<Abstract><AbstractText>We characterised a kinase over residues 200-240. © 2020 Elsevier. All rights reserved.</AbstractText></Abstract>
<PubDate><Year>2020</Year></PubDate>
<PublicationTypeList><PublicationType>Review</PublicationType></PublicationTypeList>
</Article></MedlineCitation></PubmedArticle>
<PubmedArticle><MedlineCitation><Article><ArticleTitle>No PMID here</ArticleTitle>
<Abstract><AbstractText>Residues 6-81 again.</AbstractText></Abstract></Article></MedlineCitation></PubmedArticle>
</PubmedArticleSet>"""


def _chunks():
    return rag.chunk_records(rag.parse_records(XML), size=200, overlap=40)


# --- stage 1: parse -----------------------------------------------------------------------
def test_records_carry_pmid_year_and_publication_types():
    recs = rag.parse_records(XML)
    assert [r["pmid"] for r in recs] == ["11111111", "22222222"]      # the third has no PMID
    assert recs[0]["year"] == "2014" and recs[1]["year"] == "2020"
    assert recs[0]["publication_types"] == ["Journal Article"]
    assert recs[1]["publication_types"] == ["Review"]


def test_a_record_without_a_pmid_is_dropped():
    """A passage that cannot be cited is of no use to a pipeline built on citations."""
    assert all(r["pmid"] for r in rag.parse_records(XML))
    assert "No PMID here" not in json.dumps(rag.parse_records(XML))


def test_cleaning_strips_boilerplate_and_section_labels():
    cleaned = rag.parse_records(XML, clean=True)
    raw = rag.parse_records(XML, clean=False)
    assert "All rights reserved" not in cleaned[1]["abstract"]
    assert "All rights reserved" in raw[1]["abstract"]
    assert "BACKGROUND:" in raw[0]["abstract"] and "BACKGROUND:" not in cleaned[0]["abstract"]


def test_cleaning_keeps_the_residue_numbers():
    assert "6-81" in rag.parse_records(XML, clean=True)[0]["abstract"]


def test_malformed_xml_yields_no_records_rather_than_raising():
    assert rag.parse_records("<not xml") == []
    assert rag.parse_records("") == []


# --- stage 2: chunk -------------------------------------------------------------------------
def test_chunk_size_and_overlap_are_configurable():
    small = rag.chunk_records(rag.parse_records(XML), size=80, overlap=20)
    big = rag.chunk_records(rag.parse_records(XML), size=1000, overlap=0)
    assert len(small) > len(big)
    assert all(len(c["text"]) <= 120 for c in small)


def test_every_chunk_keeps_its_citation_metadata():
    for c in _chunks():
        assert c["pmid"] and c["id"].startswith(c["pmid"]) and "year" in c


def test_an_absurd_overlap_cannot_loop_forever():
    chunks = rag.chunk_records(rag.parse_records(XML), size=50, overlap=999)
    assert 0 < len(chunks) < 200


def test_an_empty_record_produces_no_chunks():
    assert rag.chunk_records([{"pmid": "1", "year": "", "publication_types": [],
                               "title": "", "abstract": ""}]) == []


# --- stage 4: retrieval arms ------------------------------------------------------------------
def test_the_keyword_arm_finds_the_exact_residue_numbers():
    hits = rag.keyword_search(_chunks(), "residues 6-81 of FAT10", k=3)
    assert hits and "6-81" in hits[0][0]["text"]


def test_the_keyword_arm_returns_nothing_for_an_unrelated_query():
    assert rag.keyword_search(_chunks(), "zzzzz qqqqq", k=3) == []


def test_fusion_merges_two_rankings_without_comparing_their_scores():
    chunks = _chunks()
    a = [(chunks[0], 0.9), (chunks[1], 0.8)]
    b = [(chunks[1], 500.0), (chunks[0], 1.0)]           # a different scale entirely
    fused = rag.fuse(a, b)
    assert {c["id"] for c, _ in fused} == {chunks[0]["id"], chunks[1]["id"]}
    assert all(s > 0 for _, s in fused)


def test_recall_at_k_counts_only_the_first_k():
    assert rag.recall_at_k(["a", "b", "c"], ["a", "c"], 3) == 1.0
    assert rag.recall_at_k(["a", "b", "c"], ["a", "c"], 2) == 0.5
    assert rag.recall_at_k(["a"], [], 1) is None                 # nothing relevant to find
    assert rag.recall_at_k([], ["a"], 5) == 0.0


# --- the stage switches -----------------------------------------------------------------------
def test_each_stage_has_its_own_switch(monkeypatch):
    for var, field in (("RAG_CLEAN", "clean"), ("RAG_VECTOR", "use_vector"),
                       ("RAG_KEYWORD", "use_keyword"), ("RAG_RERANK", "use_rerank"),
                       ("RAG_VERIFY", "verify_citations")):
        monkeypatch.setenv(var, "off")
        assert getattr(rag.RagConfig(), field) is False, field
        monkeypatch.setenv(var, "1")
        assert getattr(rag.RagConfig(), field) is True, field
    monkeypatch.setenv("RAG_CHUNK_SIZE", "250")
    monkeypatch.setenv("RAG_TOP_K", "9")
    assert rag.RagConfig().chunk_size == 250 and rag.RagConfig().top_k == 9
    monkeypatch.setenv("RAG_CHUNK_SIZE", "not a number")
    assert rag.RagConfig().chunk_size == 700


def test_retrieval_without_the_optional_backends_falls_back_to_keyword(monkeypatch):
    monkeypatch.setattr(rag, "available", lambda: {"fastembed": False, "faiss": False})
    found = rag.retrieve(_chunks(), "residues 6-81 of FAT10", rag.RagConfig())
    assert found["stages"] == {"vector": False, "keyword": True, "rerank": False}
    assert any("not installed" in n for n in found["notes"])
    assert found["top_k"], "the keyword arm must still carry the query"


def test_a_failing_vector_store_degrades_instead_of_raising(monkeypatch):
    monkeypatch.setattr(rag, "available", lambda: {"fastembed": True, "faiss": True})

    def boom(chunks):
        raise RuntimeError("index unavailable")

    monkeypatch.setattr(rag, "VectorStore", boom)
    monkeypatch.setattr(rag, "rerank", lambda q, c, k: [])
    found = rag.retrieve(_chunks(), "residues 6-81", rag.RagConfig())
    assert found["stages"]["vector"] is True and found["vector_ranked_ids"] == []
    assert any("vector retrieval failed" in n for n in found["notes"])
    assert found["top_k"]


def test_with_both_arms_off_nothing_is_retrieved_and_nothing_is_invented(monkeypatch):
    monkeypatch.setattr(rag, "available", lambda: {"fastembed": False, "faiss": False})
    cfg = rag.RagConfig(use_vector=False, use_keyword=False)
    found = rag.retrieve(_chunks(), "anything", cfg)
    assert found["top_k"] == []
    out = rag.answer_question("anything", _chunks(), cfg, client=object())
    assert out["status"] == "pending" and out["real"] is False


# --- stage 6: citations and the two hallucination kinds ------------------------------------------
def test_spans_are_read_in_the_forms_a_paper_writes_them():
    assert rag.spans("residues 6-81 and 90–163 and 200 to 240") == {(6, 81), (90, 163), (200, 240)}
    assert rag.spans("no spans here") == set()
    assert rag.spans("81-6") == set()                       # backwards, not a span


def test_a_citation_the_model_was_not_given_is_unsupported():
    retrieved = [{"pmid": "11111111", "text": "x"}]
    v = rag.verify_citations({"claim": "a claim [PMID:99999999]"}, retrieved)
    assert v["unsupported_citations"] == ["99999999"]
    assert v["all_citations_verified"] is False


def test_an_answer_with_no_citation_at_all_is_not_counted_as_verified():
    v = rag.verify_citations({"claim": "a bare assertion"}, [{"pmid": "1", "text": "x"}])
    assert v["cited"] == [] and v["all_citations_verified"] is False


def test_an_extrinsic_hallucination_is_a_span_no_passage_states():
    retrieved = [{"pmid": "11111111", "text": "MAD2 contacts residues 6-81 of FAT10."}]
    scored = rag.score_answer(
        {"claim": "MAD2 binds residues 120-140 [PMID:11111111]", "region": "120-140",
         "domain": ""}, retrieved)
    assert scored["extrinsic_hallucination"] is True
    assert scored["intrinsic_hallucination"] is False
    assert scored["extrinsic_spans"] == [(120, 140)]


def test_an_intrinsic_hallucination_is_a_span_the_cited_passage_contradicts():
    """The answer cites one paper but reports the span from another."""
    retrieved = [{"pmid": "11111111", "text": "MAD2 contacts residues 6-81 of FAT10."},
                 {"pmid": "22222222", "text": "A kinase over residues 200-240."}]
    scored = rag.score_answer(
        {"claim": "MAD2 binds residues 200-240 [PMID:11111111]", "region": "200-240",
         "domain": ""}, retrieved)
    assert scored["intrinsic_hallucination"] is True
    assert scored["extrinsic_hallucination"] is False       # some passage does say 200-240
    assert scored["intrinsic_spans"] == [(200, 240)]


def test_a_grounded_answer_is_neither():
    retrieved = [{"pmid": "11111111", "text": "MAD2 contacts residues 6-81 of FAT10."}]
    scored = rag.score_answer(
        {"claim": "MAD2 binds residues 6-81 [PMID:11111111]", "region": "6-81",
         "domain": "UBL1"}, retrieved)
    assert not scored["intrinsic_hallucination"] and not scored["extrinsic_hallucination"]
    assert scored["citations"]["all_citations_verified"] is True


def test_a_fabricated_citation_counts_as_extrinsic_even_with_a_right_span():
    retrieved = [{"pmid": "11111111", "text": "MAD2 contacts residues 6-81 of FAT10."}]
    scored = rag.score_answer({"claim": "residues 6-81 [PMID:33333333]", "region": "6-81",
                               "domain": ""}, retrieved)
    assert scored["extrinsic_hallucination"] is True


# --- the whole pipeline with a scripted model -----------------------------------------------------
class _FakeLLM:
    def __init__(self, payload):
        self.payload = payload
        self.completions = self
        self.chat = self

    def create(self, **kwargs):
        self.prompt = kwargs["messages"][0]["content"]

        class M:
            pass
        m, c = M(), M()
        c.message = M()
        c.message.content = self.payload
        m.choices = [c]
        return m


def test_the_model_is_shown_the_passages_with_their_pmids(monkeypatch):
    monkeypatch.setattr(rag, "available", lambda: {"fastembed": False, "faiss": False})
    client = _FakeLLM(json.dumps({"claim": "residues 6-81 [PMID:11111111]", "region": "6-81",
                                  "domain": "UBL1", "pmids": ["11111111"]}))
    out = rag.answer_question("which residues of FAT10 bind MAD2", _chunks(),
                              rag.RagConfig(), client=client)
    assert out["status"] == "ok"
    assert "[PMID:11111111]" in client.prompt and "Use ONLY the passages below" in client.prompt
    assert out["grounding"]["citations"]["all_citations_verified"] is True
    assert out["passages"] and all(p["pmid"] for p in out["passages"])


def test_a_fabricated_citation_is_flagged_on_the_output(monkeypatch):
    monkeypatch.setattr(rag, "available", lambda: {"fastembed": False, "faiss": False})
    client = _FakeLLM(json.dumps({"claim": "residues 6-81 [PMID:87654321]", "region": "6-81",
                                  "domain": "", "pmids": ["87654321"]}))
    out = rag.answer_question("which residues", _chunks(), rag.RagConfig(), client=client)
    assert out["flags"] and "87654321" in out["flags"][0]


def test_unparseable_model_output_is_kept_as_a_claim_not_dropped(monkeypatch):
    monkeypatch.setattr(rag, "available", lambda: {"fastembed": False, "faiss": False})
    out = rag.answer_question("residues of FAT10", _chunks(), rag.RagConfig(),
                              client=_FakeLLM("not json at all"))
    assert out["answer"]["claim"].startswith("not json")
    assert out["answer"]["region"] == ""                 # nothing is invented for it


def test_verification_can_be_switched_off(monkeypatch):
    monkeypatch.setattr(rag, "available", lambda: {"fastembed": False, "faiss": False})
    client = _FakeLLM(json.dumps({"claim": "x [PMID:99999999]", "region": "", "domain": ""}))
    out = rag.answer_question("residues of FAT10", _chunks(),
                              rag.RagConfig(verify_citations=False), client=client)
    assert out["grounding"] == {} and "flags" not in out


def test_a_corpus_fingerprint_is_stable_and_content_dependent():
    a, b = _chunks(), _chunks()
    assert rag.corpus_fingerprint(a) == rag.corpus_fingerprint(b)
    changed = [dict(c) for c in a]
    changed[0]["text"] += " extra"
    assert rag.corpus_fingerprint(changed) != rag.corpus_fingerprint(a)


def test_available_never_raises():
    assert set(rag.available()) == {"fastembed", "faiss"}


def test_a_query_that_matches_nothing_is_pending_rather_than_answered(monkeypatch):
    """With no passage retrieved the model is never called: there is nothing to ground an
    answer in, and a pipeline that answers anyway is the thing this step exists to stop."""
    monkeypatch.setattr(rag, "available", lambda: {"fastembed": False, "faiss": False})

    class _MustNotBeCalled:
        chat = property(lambda self: (_ for _ in ()).throw(
            AssertionError("the model was called with no passages")))

    out = rag.answer_question("zzzzz", _chunks(), rag.RagConfig(), client=_MustNotBeCalled())
    assert out["status"] == "pending" and out["real"] is False
    assert "no passage was retrieved" in out["reason"]


# --- literature.py now goes through the pipeline --------------------------------------------
def test_retrieve_binding_region_uses_the_pipeline_when_it_can(monkeypatch):
    from agent import literature

    monkeypatch.setattr(literature, "search_pubmed",
                        lambda q, **k: (["11111111"], "MAD2 contacts residues 6-81 of FAT10."))
    monkeypatch.setattr(rag, "build_corpus", lambda pmids, cfg: ([], _chunks()))
    monkeypatch.setattr(rag, "available", lambda: {"fastembed": False, "faiss": False})
    monkeypatch.setattr(literature, "make_client",
                        lambda: (_ for _ in ()).throw(AssertionError("the old path ran")))
    monkeypatch.setattr(rag, "answer_question", lambda q, c, cfg, client=None: {
        "status": "ok",
        "answer": {"claim": "residues 6-81 [PMID:11111111]", "region": "6-81", "domain": "UBL1"},
        "grounding": {"intrinsic_hallucination": False, "extrinsic_hallucination": False,
                      "citations": {"cited": ["11111111"], "all_citations_verified": True}},
        "passages": [{"id": "11111111#0", "pmid": "11111111", "year": "2014"}],
        "retrieval": {"stages": {"vector": False, "keyword": True, "rerank": False}}})

    out = literature.retrieve_binding_region("FAT10 MAD2")
    assert out["pipeline"] == "rag" and out["citations_verified"] is True
    assert out["region"] == "6-81" and out["pmids"] == ["11111111"]
    assert out["grounding"] == {"intrinsic_hallucination": False,
                                "extrinsic_hallucination": False}


def test_the_pipeline_can_be_switched_off_for_literature(monkeypatch):
    from agent import literature

    monkeypatch.setenv("LITERATURE_RAG", "off")
    monkeypatch.setattr(literature, "search_pubmed", lambda q, **k: (["1"], "some abstract text"))
    monkeypatch.setattr(literature, "retrieve_binding_region_rag",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("RAG ran")))
    monkeypatch.setattr(literature, "make_client", lambda: _FakeLLM('{"claim": "old path"}'))
    assert literature.retrieve_binding_region("q")["claim"] == "old path"


def test_a_pipeline_that_cannot_run_falls_back_instead_of_failing(monkeypatch):
    from agent import literature

    monkeypatch.setattr(literature, "search_pubmed", lambda q, **k: (["1"], "some abstract text"))
    monkeypatch.setattr(rag, "build_corpus",
                        lambda pmids, cfg: (_ for _ in ()).throw(RuntimeError("no index")))
    monkeypatch.setattr(literature, "make_client", lambda: _FakeLLM('{"claim": "fallback path"}'))
    out = literature.retrieve_binding_region("q")
    assert out["claim"] == "fallback path" and out.get("pipeline") != "rag"


def test_an_empty_corpus_falls_back_rather_than_answering_from_nothing(monkeypatch):
    from agent import literature

    monkeypatch.setattr(literature, "search_pubmed", lambda q, **k: (["1"], "text"))
    monkeypatch.setattr(rag, "build_corpus", lambda pmids, cfg: ([], []))
    monkeypatch.setattr(literature, "make_client", lambda: _FakeLLM('{"claim": "fallback"}'))
    assert literature.retrieve_binding_region("q")["claim"] == "fallback"


# --- the provenance string must state what actually happened --------------------------------
def _rag_out(**over):
    base = {"status": "ok",
            "answer": {"claim": "residues 6-81 [PMID:11111111]", "region": "6-81",
                       "domain": "UBL1"},
            "grounding": {"citations": {"cited": ["11111111"],
                                        "all_citations_verified": True}},
            "passages": [{"id": "11111111#0", "pmid": "11111111"}],
            "retrieval": {"stages": {}}}
    base.update(over)
    return base


def _run(monkeypatch, rag_out, pmids=("11111111", "22222222")):
    from agent import literature
    monkeypatch.setattr(literature, "search_pubmed", lambda q, **k: (list(pmids), "text"))
    monkeypatch.setattr(rag, "build_corpus", lambda p, cfg: ([], _chunks()))
    monkeypatch.setattr(rag, "answer_question", lambda *a, **k: rag_out)
    monkeypatch.setattr(literature, "make_client",
                        lambda: (_ for _ in ()).throw(AssertionError("the old path ran")))
    return literature.retrieve_binding_region("q")


def test_verified_citations_are_described_as_verified(monkeypatch):
    out = _run(monkeypatch, _rag_out())
    assert "every citation verified" in out["source"] and "11111111" in out["source"]


def test_a_failed_verification_is_never_described_as_verified(monkeypatch):
    """This string is printed to the reader under a 'live PubMed' label, so it may not
    claim a check that failed."""
    out = _run(monkeypatch, _rag_out(grounding={"citations": {
        "cited": ["11111111"], "all_citations_verified": False}}))
    assert "CITATIONS NOT VERIFIED" in out["source"]
    assert "every citation verified" not in out["source"]
    assert out["citations_verified"] is False


def test_verification_switched_off_says_so_rather_than_claiming_a_check(monkeypatch):
    out = _run(monkeypatch, _rag_out(grounding={}))
    assert "verification was switched off" in out["source"]
    assert "verified against" not in out["source"]
    assert out["citations_verified"] is None


def test_an_answer_citing_nothing_is_not_attributed_to_the_whole_corpus(monkeypatch):
    """An uncited claim must not borrow the authority of every paper in the index."""
    out = _run(monkeypatch, _rag_out(grounding={"citations": {
        "cited": [], "all_citations_verified": False}}))
    assert out["pmids"] == []
    assert "22222222" not in out["source"] and "11111111" not in out["source"]
    assert "cited none" in out["source"]


def test_held_out_pmids_are_never_indexed(monkeypatch):
    """The parameter exists to keep a benchmark pair's own complex papers out; it is applied,
    not ignored."""
    from agent import literature
    seen = {}
    monkeypatch.setattr(rag, "build_corpus",
                        lambda pmids, cfg: (seen.setdefault("pmids", list(pmids)), ([], _chunks()))[1])
    monkeypatch.setattr(rag, "answer_question", lambda *a, **k: _rag_out())
    literature.retrieve_binding_region_rag("q", ["111", "222", "333"], exclude_pmids=["222"])
    assert seen["pmids"] == ["111", "333"]


def test_withholding_every_pmid_falls_back_rather_than_indexing_nothing(monkeypatch):
    from agent import literature
    monkeypatch.setattr(rag, "build_corpus",
                        lambda *a: (_ for _ in ()).throw(AssertionError("indexed an empty corpus")))
    assert literature.retrieve_binding_region_rag("q", ["111"], exclude_pmids=["111"]) is None
