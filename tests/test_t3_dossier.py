"""T3 - the defensible dossier: every line sourced or pending, verdict three-way."""
import json

import pytest

from analysis import build_report as br

FAT10, MAD2 = "O15205", "Q13257"
UBL1 = {"uniprot": FAT10, "residue_range": "[6, 81]",
        "expected_region": "Ubiquitin-like 1 (N-terminal domain)",
        "source": "UniProt O15205 feature table; Theng et al. 2014 PNAS; NMR PDB 2MBE"}
CORE = ["G165", "G164", "I163", "C162", "Y161", "C160"]      # the persistent MD interface


def _face(recurrent, pdb_ids=("7pyv",), n_partners=3):
    return {"status": None, "n_partners": n_partners,
            "recurrent_residues": list(recurrent),
            "partners": [{"pdb_ids": list(pdb_ids), "residues": list(recurrent),
                          "n_residues": len(recurrent)}]}


def _dossier(**over):
    kw = {"pair": "FAT10–MAD2",
          "predicted": {FAT10: {"residues": CORE, "source": "analysis/md_interface_scores.json",
                                "method": "MD-contacts(100ns), occupancy >= 0.5"},
                        MAD2: {}},
          "expected": UBL1,
          "faces": {FAT10: _face(range(157, 166)), MAD2: _face(range(100, 120))},
          "literature": {"pmids": [], "error": "UpstreamUnavailable"},
          "terminal": {}}
    kw.update(over)
    return br.build_dossier(**kw)


# --- the acceptance criterion -------------------------------------------------------------
def test_no_conclusion_line_is_unsourced():
    """Every line either carries a source or is marked pending. Nothing is asserted bare."""
    term = {FAT10: {"status": "caution", "reason": "near the C-terminus",
                    "basis": "reported prediction failure mode", "sequence_length": 165}}
    variants = (_dossier(), _dossier(expected=None), _dossier(faces={}, literature=None),
                _dossier(terminal=term),                      # exercises the `method` kind
                _dossier(literature={"pmids": ["1"], "abstracts": "residue 165 is buried"}))
    seen_kinds = set()
    for d in variants:
        assert d["lines"]
        for x in d["lines"]:
            assert x["status"] in ("sourced", "pending")
            if x["status"] == "sourced":
                assert x["source"].strip()
                assert x["source_kind"] in ("pdb", "pmid", "local_file", "method")
                seen_kinds.add(x["source_kind"])
            else:
                assert x["source"] == "" and x["source_kind"] == "none"
    # every kind the real output can emit is covered by the fixtures above
    assert seen_kinds == {"pdb", "pmid", "local_file", "method"}


def test_the_rendered_page_marks_every_unsourced_line():
    d = _dossier()
    text = br.render_dossier(d)
    assert text.count("**pending — no source**") == d["n_pending"]
    for x in d["lines"]:
        if x["status"] == "sourced":
            assert x["source"] in text


def test_a_verdict_always_names_what_it_rests_on_or_is_insufficient():
    for d in (_dossier(), _dossier(expected=None), _dossier(predicted={})):
        v = d["verdict"]
        assert v["verdict"] in ("supported", "contradicted", "insufficient")
        if v["verdict"] != "insufficient":
            assert [x for x in v["rests_on"] if x and x.strip()]


def test_line_rejects_an_unknown_source_kind():
    with pytest.raises(ValueError):
        br.line("s", "c", "src", "guesswork")


def test_a_source_kind_of_none_is_pending_however_the_source_reads():
    assert br.line("s", "c", "looks like a source", "none")["status"] == "pending"
    assert br.line("s", "c", "   ", "pdb")["status"] == "pending"


# --- the required content -------------------------------------------------------------------
def test_the_dossier_covers_all_five_required_subjects():
    sections = {x["section"].split(" (")[0] for x in _dossier()["lines"]}
    assert sections == {"Predicted interface", "Same face with other partners",
                        "Literature mutagenesis of those residues", "Terminal-proximity trap"}
    assert _dossier()["verdict"]["verdict"]                      # the fifth: the verdict


def test_the_partner_face_line_cites_pdb_entries():
    d = _dossier()
    face_lines = [x for x in d["lines"] if x["section"].startswith("Same face")]
    assert face_lines and all(x["source"].startswith("PDB") for x in face_lines)


def test_the_terminal_trap_line_is_carried_through():
    term = {FAT10: {"status": "caution", "reason": "8 of 15 residues sit near a terminus",
                    "basis": "reported prediction failure mode", "sequence_length": 165}}
    d = _dossier(terminal=term)
    hit = [x for x in d["lines"] if x["section"].startswith("Terminal-proximity")][0]
    assert hit["status"] == "sourced" and "165" in hit["source"]
    assert hit["source_kind"] == "method"            # computed here, not read from a record
    assert "agent/structures.py" in hit["source"] and FAT10 in hit["source"]
    assert "near a terminus" in hit["claim"]


# --- the verdict ------------------------------------------------------------------------------
def test_the_fat10_mad2_verdict_is_contradicted():
    """The preserved finding: the persistent MD interface is C-terminal, the expectation is
    UBL1 6-81, and they do not overlap."""
    v = _dossier()["verdict"]
    assert v["verdict"] == "contradicted" and v["subject"] == FAT10
    assert "does not choose between them" in v["reason"]


def test_transient_contacts_inside_ubl1_do_not_flip_the_verdict():
    """K31 and R60 are low-occupancy contacts inside UBL1. Counting them as the interface
    would turn the contradiction into an overlap, so the dossier uses the persistent core."""
    assert br.OCCUPANCY_CORE == 0.5
    loose = _dossier(predicted={FAT10: {"residues": CORE + ["K31", "R60"],
                                        "source": "f"}, MAD2: {}})
    assert loose["verdict"]["verdict"] == "supported"             # what the bug looked like
    assert _dossier()["verdict"]["verdict"] == "contradicted"     # what the core gives


def test_an_overlapping_prediction_is_supported():
    d = _dossier(predicted={FAT10: {"residues": ["K31", "R60"], "source": "f"}, MAD2: {}})
    assert d["verdict"]["verdict"] == "supported" and "2 residue(s)" in d["verdict"]["reason"]


def test_no_prediction_at_all_is_insufficient():
    assert _dossier(predicted={})["verdict"]["verdict"] == "insufficient"
    assert _dossier(predicted={FAT10: {"residues": []}})["verdict"]["verdict"] == "insufficient"


def test_an_expectation_for_a_protein_with_no_prediction_is_insufficient():
    d = _dossier(expected={**UBL1, "uniprot": MAD2})
    assert d["verdict"]["verdict"] == "insufficient" and d["verdict"]["subject"] == MAD2
    assert "nothing was predicted for that protein" in d["verdict"]["reason"]


def test_without_an_expectation_a_reused_face_can_support_the_prediction():
    d = _dossier(expected=None)
    assert d["verdict"]["verdict"] == "supported"
    assert "reuses with other partners" in d["verdict"]["reason"]
    assert d["verdict"]["rests_on"] == ["PDB 7PYV"]


def test_without_an_expectation_and_without_an_overlapping_face_it_is_insufficient():
    d = _dossier(expected=None, faces={FAT10: _face(range(1, 20))})
    assert d["verdict"]["verdict"] == "insufficient"


def test_an_unsourced_expectation_cannot_produce_a_verdict():
    d = _dossier(expected={**UBL1, "source": "  "})
    assert d["verdict"]["verdict"] in ("supported", "insufficient")
    assert "expected region" not in d["verdict"]["reason"] or \
        d["verdict"]["verdict"] == "supported"


# --- numbering is never crossed between proteins -----------------------------------------------
def test_one_proteins_residues_are_never_compared_with_anothers_face():
    """MAD2's interface positions overlap FAT10's predicted numbers arithmetically; the
    dossier must not report that as agreement."""
    d = _dossier(faces={FAT10: _face([1, 2, 3]), MAD2: _face(range(157, 166))})
    mad2_lines = [x for x in d["lines"] if x["section"].endswith(f"({MAD2})")
                  and x["section"].startswith("Same face")]
    assert any("no predicted interface for this protein" in x["claim"] for x in mad2_lines)
    assert not any("overlaps that reused face" in x["claim"] for x in mad2_lines)


def test_a_pending_partner_face_says_why():
    d = _dossier(faces={FAT10: {"status": "pending", "reason": "PDBe could not be reached"}})
    hit = [x for x in d["lines"] if x["section"].startswith("Same face")][0]
    assert hit["status"] == "pending" and "PDBe could not be reached" in hit["claim"]


# --- range parsing --------------------------------------------------------------------------
@pytest.mark.parametrize("value,first_last", [
    ("[6, 81]", (6, 81)), ([6, 81], (6, 81)), ((6, 81), (6, 81)),
    ("6-81", (6, 81)), ("6–81", (6, 81)), (" 6 to 81 ", (6, 81)), ("90, 163", (90, 163)),
])
def test_a_residue_range_is_read_in_every_shape_the_tools_emit(value, first_last):
    pos = br.parse_range(value)
    assert (pos[0], pos[-1]) == first_last


@pytest.mark.parametrize("value", [None, "", "unknown", "81-6", "0-5", [1], [1, 2, 3], "abc-def"])
def test_an_unreadable_range_is_empty_rather_than_guessed(value):
    assert br.parse_range(value) == []


# --- the literature line ------------------------------------------------------------------
def test_a_residue_mentioned_in_an_abstract_is_reported_with_its_pmids():
    lit = {"pmids": ["12345", "67890"],
           "abstracts": "The C160A mutant abolished binding, whereas residue 163 was unaffected."}
    out = br.mutation_lines(FAT10, lit, [160, 163, 999])
    assert out[0]["status"] == "sourced" and out[0]["source"] == "PMID 12345, 67890"
    assert "160, 163" in out[0]["claim"] and "999" not in out[0]["claim"]
    assert "not proof that the residue was mutated" in out[0]["claim"]


def test_a_position_is_not_matched_inside_a_longer_number():
    lit = {"pmids": ["1"], "abstracts": "a 1600-residue protein with no mutagenesis"}
    assert "none of the predicted residues" in br.mutation_lines(FAT10, lit, [160])[0]["claim"]


def test_abstracts_without_mutagenesis_are_not_described_as_mutagenesis():
    lit = {"pmids": ["1"], "abstracts": "Residue 160 lies in the core of the fold."}
    assert "no mutagenesis is described" in br.mutation_lines(FAT10, lit, [160])[0]["claim"]


def test_no_abstracts_is_pending_and_names_the_failure():
    out = br.mutation_lines(FAT10, {"pmids": [], "error": "UpstreamUnavailable"}, [160])
    assert out[0]["status"] == "pending" and "UpstreamUnavailable" in out[0]["claim"]


# --- the live wiring, exercised offline ---------------------------------------------------
def test_gather_dossier_wires_the_real_tools_and_keeps_evidence_per_protein(monkeypatch):
    """gather_dossier's plumbing, with every outside call replaced."""
    from agent import cases as cases_mod
    from agent import structures, tools

    case = cases_mod.default_case()
    monkeypatch.setattr(br, "get_md_interface_scores",
                        lambda *a, **k: {"occupancy": {"G165": 0.9, "C160": 0.8, "K31": 0.115},
                                         "method": "MD-contacts(100ns)",
                                         "source": "analysis/md_interface_scores.json"})
    monkeypatch.setattr(br, "get_expected_interface_region", lambda acc: dict(UBL1, uniprot=acc))
    monkeypatch.setattr(tools, "get_partner_interfaces",
                        lambda acc: _face([160, 165], pdb_ids=("7pyv",)))
    monkeypatch.setattr(tools, "validate_residues",
                        lambda acc, res: {"sequence_length": 165, "n_mismatches": 0})
    monkeypatch.setattr(structures, "terminal_proximity_check",
                        lambda res, n, **k: {"status": "caution", "reason": "near the C-terminus",
                                             "basis": "reported failure mode", "sequence_length": n}
                        if res else {"status": "pending", "reason": "no residues"})
    monkeypatch.setattr("agent.literature.search_pubmed",
                        lambda q, **k: (["999"], "no mention of these positions"))

    d = br.gather_dossier(case)
    assert d["verdict"]["verdict"] == "contradicted"        # K31 is transient, core is C-terminal
    pred = [x for x in d["lines"] if x["section"] == f"Predicted interface ({case.uniprot_a})"][0]
    assert "165, 160" in pred["claim"] and "31" not in pred["claim"]
    assert "occupancy >= 0.5" in pred["claim"]
    # the partner protein has no prediction, so nothing is compared for it
    other = [x for x in d["lines"] if x["section"].endswith(f"({case.uniprot_b})")]
    assert any("nothing to check" in x["claim"] for x in other)


def test_the_rendered_page_warns_that_a_shared_residue_is_not_a_shared_binding_mode():
    """A ubiquitin-like modifier presents its C-terminal diglycine to every enzyme that
    conjugates it, so a C-terminal overlap with a conjugation complex proves nothing."""
    text = br.render_dossier(_dossier())
    assert "not** evidence of the same binding mode" in text
    assert "diglycine" in text and "conjugat" in text


def test_the_committed_dossier_renders_exactly_the_committed_markdown():
    """The .md next to it must be what render_dossier makes of the .json, so the page a
    reader opens cannot drift from the data behind it."""
    import json
    from pathlib import Path as _P
    root = _P(__file__).resolve().parent.parent
    j, m = root / "results" / "t3_dossier.json", root / "results" / "t3_dossier.md"
    if not (j.exists() and m.exists()):
        pytest.skip("results/t3_dossier.* not generated yet")
    d = json.loads(j.read_text(encoding="utf-8"))
    assert br.render_dossier(d) == m.read_text(encoding="utf-8")
    assert d["verdict"]["verdict"] == "contradicted"
    assert d["case"]["id"] and d["generated_at"]
    assert d["n_sourced"] + d["n_pending"] == len(d["lines"])
    for x in d["lines"]:
        assert (x["status"] == "sourced") == bool(x["source"].strip())


# --- the dossier must not reach around the leakage filter -----------------------------------
def test_the_dossier_uses_the_filtered_literature_path_for_a_benchmark_pair(monkeypatch):
    """Calling search_pubmed directly would pull in the very papers that report the pair's
    own complex. The dossier must go through the agent's tool, which filters them."""
    from agent import cases as cases_mod
    from agent import leakage, structures, tools

    case = cases_mod.find_case("mdm2_p53")
    seen = {}

    def fake_search_literature(query=None):
        seen["via_tool"] = True
        seen["case"] = cases_mod.active_case().id
        return {"retrieved_live": True, "pmids": ["111"], "abstracts": "residue 20 is buried"}

    def must_not_be_called(*a, **k):
        raise AssertionError("gather_dossier went straight to PubMed, bypassing the filter")

    monkeypatch.setattr(tools, "search_literature", fake_search_literature)
    monkeypatch.setattr("agent.literature.search_pubmed", must_not_be_called)
    monkeypatch.setattr(br, "get_md_interface_scores",
                        lambda *a, **k: {"occupancy": {"K20": 0.9}, "method": "m", "source": "f"})
    monkeypatch.setattr(br, "get_expected_interface_region", lambda acc: {})
    monkeypatch.setattr(tools, "get_partner_interfaces",
                        lambda acc: {"status": "pending", "reason": "no data"})
    monkeypatch.setattr(tools, "validate_residues", lambda acc, res: {"sequence_length": 393})
    monkeypatch.setattr(structures, "terminal_proximity_check",
                        lambda res, n, **k: {"status": "pending", "reason": "not assessed"})
    monkeypatch.setattr(leakage, "co_complex_entries", lambda c: {"1YCR"})

    d = br.gather_dossier(case)
    assert seen["via_tool"] is True and seen["case"] == "mdm2_p53"
    assert d["case"]["benchmark"] is True


def test_a_dossier_that_mentions_a_held_out_complex_is_withheld(monkeypatch):
    """leakage.guard is the last net over the finished dossier, as over every tool output."""
    from agent import cases as cases_mod
    from agent import leakage, structures, tools

    case = cases_mod.find_case("mdm2_p53")
    monkeypatch.setattr(br, "get_md_interface_scores",
                        lambda *a, **k: {"occupancy": {"K20": 0.9}, "method": "m",
                                         "source": "see PDB 1YCR"})      # a leak, on purpose
    monkeypatch.setattr(br, "get_expected_interface_region", lambda acc: {})
    monkeypatch.setattr(tools, "search_literature",
                        lambda query=None: {"pmids": [], "abstracts": ""})
    monkeypatch.setattr(tools, "get_partner_interfaces",
                        lambda acc: {"status": "pending", "reason": "no data"})
    monkeypatch.setattr(tools, "validate_residues", lambda acc, res: {"sequence_length": 393})
    monkeypatch.setattr(structures, "terminal_proximity_check",
                        lambda res, n, **k: {"status": "pending", "reason": "not assessed"})

    d = br.gather_dossier(case)
    assert "1ycr" not in json.dumps(d).lower()
    assert d["verdict"]["verdict"] == "insufficient" and "withheld" in d["verdict"]["reason"]
    assert d["lines"] == []
