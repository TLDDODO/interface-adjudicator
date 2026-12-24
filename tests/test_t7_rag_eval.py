"""T7 - the script that produces every committed RAG number. Offline: no request is made.

The point of greatest consequence here is leakage. The report claims "the pair's own
co-complex papers are removed before anything is indexed"; these tests are what makes that
a checked statement rather than a sentence in a document.
"""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _load():
    spec = importlib.util.spec_from_file_location("run_rag_eval",
                                                  ROOT / "scripts" / "run_rag_eval.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ev = _load()


# --- leakage: the guarantee the report makes ------------------------------------------------
def test_a_benchmark_pairs_own_complex_papers_never_reach_the_corpus(monkeypatch):
    from agent import cases as cases_mod, leakage

    case = [c for c in cases_mod.load_benchmark() if c.id == "mdm2_p53"][0]
    withheld = set(leakage.co_complex_pmids(case))
    assert withheld, "this test is vacuous unless the case really has co-complex PMIDs"

    seen = {}

    def fake_search(query, retmax=8, exclude_pmids=()):
        seen["excluded"] = set(str(p) for p in exclude_pmids)
        # Return what PubMed would return if the filter had NOT been applied.
        kept = [p for p in ["30000001", "30000002"] if p not in seen["excluded"]]
        return kept, "abstract text"

    monkeypatch.setattr(ev, "search_pubmed", fake_search)
    q = ev.build_question(case)
    assert seen["excluded"] >= {str(p) for p in withheld}
    assert not (set(q["pmids"]) & {str(p) for p in withheld})
    assert q["n_excluded_pmids"] == len(withheld)


@pytest.mark.parametrize("case_id", ["b2cl1_bak", "cdk2_ccna2", "mdm2_p53", "pcna_cdn1a",
                                     "rash_raf1"])
def test_every_benchmark_pair_passes_its_held_out_pmids_to_the_search(monkeypatch, case_id):
    from agent import cases as cases_mod, leakage

    case = [c for c in cases_mod.load_benchmark() if c.id == case_id][0]
    captured = {}
    monkeypatch.setattr(ev, "search_pubmed", lambda q, retmax=8, exclude_pmids=():
                        (captured.setdefault("x", list(exclude_pmids)), ([], ""))[1])
    ev.build_question(case)
    assert captured["x"] == list(leakage.co_complex_pmids(case))


def test_the_fat10_case_withholds_nothing_because_no_complex_exists(monkeypatch):
    from agent import cases as cases_mod

    captured = {}
    monkeypatch.setattr(ev, "search_pubmed", lambda q, retmax=8, exclude_pmids=():
                        (captured.setdefault("x", list(exclude_pmids)), (["1"], ""))[1])
    q = ev.build_question(cases_mod.default_case())
    assert captured["x"] == [] and q["n_excluded_pmids"] == 0


def test_the_ground_truth_span_is_never_put_in_the_question_text(monkeypatch):
    """Recall scoring may see the answer; the model may not."""
    from agent import cases as cases_mod

    case = [c for c in cases_mod.load_benchmark() if c.id == "mdm2_p53"][0]
    monkeypatch.setattr(ev, "search_pubmed", lambda q, retmax=8, exclude_pmids=(): ([], ""))
    q = ev.build_question(case)
    for lo, hi in q["reference_spans"]:
        assert f"{lo}-{hi}" not in q["question"]
        assert str(lo) not in q["question"] and str(hi) not in q["question"]
    # Digits do appear - protein names carry them (p53, MDM2) - so the check above is on the
    # ground-truth numbers themselves, not on digits in general.
    assert q["question"].startswith("Which residues or domain of")


# --- how the reference span is derived ------------------------------------------------------
class _Case:
    def __init__(self, gt, benchmark=True):
        self.ground_truth, self.benchmark = gt, benchmark
        self.id = self.name_a = self.name_b = self.literature_query = "x"


def test_the_reference_span_spans_the_ground_truth_residues():
    spans, source = ev.reference_spans(
        _Case({"interface_residues": {"P04637": [19, 23, 26]}, "source": "PDBe 1YCR"}))
    assert spans == [(19, 26)] and "P04637 19-26" in source and "PDBe 1YCR" in source


def test_a_case_without_ground_truth_falls_back_to_the_cited_expectation():
    spans, source = ev.reference_spans(_Case({}, benchmark=False))
    assert spans == [ev.FAT10_EXPECTATION]
    assert "expectation, not " + "ground truth" in source
    assert "no experimental FAT10-MAD2 complex exists" in source


def test_non_numeric_residues_do_not_become_a_span():
    spans, _ = ev.reference_spans(_Case({"interface_residues": {"P1": ["Lys24", None]}}))
    assert spans == [ev.FAT10_EXPECTATION]      # nothing usable -> the labelled fallback


# --- what counts as a relevant passage -------------------------------------------------------
def _chunk(cid, text):
    return {"id": cid, "text": text, "pmid": cid.split("#")[0]}


def test_a_passage_is_relevant_when_its_span_overlaps_the_reference():
    chunks = [_chunk("1#0", "binds residues 20-30"), _chunk("2#0", "residues 200-240"),
              _chunk("3#0", "no numbers at all")]
    assert ev.relevant_ids(chunks, [(19, 26)]) == ["1#0"]


def test_touching_at_a_single_residue_counts_as_overlap():
    assert ev.relevant_ids([_chunk("1#0", "residues 26-40")], [(19, 26)]) == ["1#0"]
    assert ev.relevant_ids([_chunk("1#0", "residues 27-40")], [(19, 26)]) == []


def test_prose_without_numbers_counts_as_not_relevant():
    """Deliberate: it makes every recall figure a lower bound rather than a judgement call."""
    assert ev.relevant_ids([_chunk("1#0", "binds the N-terminal transactivation domain")],
                           [(19, 26)]) == []


def test_a_passage_is_counted_once_however_many_spans_it_states():
    assert ev.relevant_ids([_chunk("1#0", "residues 20-30 and 21-25 and 22-24")],
                           [(19, 26)]) == ["1#0"]


# --- the summary arithmetic -------------------------------------------------------------------
def _row(**kw):
    base = {"status": "ok", "n_relevant_passages": 1, "recall_vector": 0.0,
            "recall_keyword": 1.0, "recall_fused_before_rerank": 1.0,
            "recall_after_rerank": 0.5, "rerank_changed_top_k": True}
    base.update(kw)
    return base


def test_only_questions_with_a_relevant_passage_are_scored():
    rows = [_row(), _row(n_relevant_passages=0, recall_keyword=0.0),
            {"status": "pending", "reason": "upstream"}]
    s = ev.summarise(rows)
    assert s["questions"] == 3 and s["questions_with_a_relevant_passage"] == 1
    assert s["recall_keyword"] == 1.0            # the unscorable rows do not drag it to 0.5


def test_recall_is_none_rather_than_zero_when_nothing_was_scorable():
    s = ev.summarise([_row(n_relevant_passages=0)])
    assert s["questions_with_a_relevant_passage"] == 0 and s["recall_keyword"] is None


def test_the_hallucination_rates_are_counted_over_generated_answers_only():
    gen = {"intrinsic_hallucination": False, "extrinsic_hallucination": True,
           "all_citations_verified": False}
    rows = [_row(generation=gen), _row(generation={**gen, "extrinsic_hallucination": False,
                                                   "all_citations_verified": True}),
            _row()]                                # no generation for this one
    s = ev.summarise(rows)
    assert s["generated"] == 2
    assert s["extrinsic_hallucination_rate"] == 0.5
    assert s["intrinsic_hallucination_rate"] == 0.0
    assert s["citations_verified_rate"] == 0.5


def test_no_generation_means_no_hallucination_figures_at_all():
    """Better an absent number than a 0% that was never measured."""
    s = ev.summarise([_row()])
    assert "intrinsic_hallucination_rate" not in s and "generated" not in s


# --- the report ---------------------------------------------------------------------------------
def test_a_switched_off_arm_renders_as_off_not_as_a_measured_zero():
    data = {"status": "ok", "generated_at": "t", "model": "m",
            "questions": [{"case": "c", "pmids": [], "n_excluded_pmids": 0,
                           "reference_source": "s"}],
            "runs": [{"ablation": "vector_only",
                      "config": {"use_vector": True, "use_keyword": False, "use_rerank": True},
                      "summary": ev.summarise([_row(recall_keyword=0.0)])}]}
    row = [l for l in ev.render(data).splitlines() if l.startswith("| `vector_only`")][0]
    assert "| off |" in row
    assert row.count("0.00") <= 1       # the vector arm's own 0.00 may stay; keyword's is off


def test_a_blocked_measurement_renders_as_blocked_rather_than_as_numbers():
    out = ev.render({"status": "BLOCKED", "reason": "no corpus could be fetched"})
    assert "No measurement" in out and "no corpus could be fetched" in out


def test_the_committed_report_matches_the_committed_json():
    """The .md is a view of the .json; it cannot drift into holding its own numbers."""
    data = json.loads((ROOT / "results" / "rag_metrics.json").read_text(encoding="utf-8"))
    assert ev.render(data) == (ROOT / "results" / "rag_metrics.md").read_text(encoding="utf-8")
