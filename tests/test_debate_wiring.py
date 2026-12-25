"""The debate is convened by the loop, over this case's own conflicting evidence.

Before this, debate.py was reachable only if the model chose the `convene_debate` tool, its
domain boundaries were FAT10's four hardcoded regions, and its evidence came from one file on
disk. These tests pin the three things that changed and the two that must not: no debate
without a conflict, and no invented boundary when UniProt is unreachable.
"""
from __future__ import annotations
import json
import pytest

from agent import debate, cases, run_agent


def _partner(uniprot, regions):
    return {"tool": "get_partner_interfaces",
            "args": {"uniprot_acc": uniprot},
            "result": {"uniprot": uniprot, "n_partners": 2, "recurrent_regions": regions}}


def _annotation(uniprot, feats):
    return {"tool": "get_expected_interface_region", "args": {},
            "result": {"proteins": {uniprot: {"features": feats}}}}


def _transcript(*actions):
    return [{"step": 1, "actions": list(actions)}]


# --- a conflict is two sources that share no residue -------------------------------------
def test_disjoint_claims_from_two_sources_are_a_conflict():
    t = _transcript(_partner("P12345", [[10, 20]]),
                    _annotation("P12345", [{"start": 100, "end": 140, "type": "Domain"}]))
    conflict = debate.detect_conflict(t, "P12345")
    assert conflict is not None
    assert {s["source_kind"] for s in conflict["sides"]} == {"partner", "annotation"}
    assert "10-20" in conflict["summary"] and "100-140" in conflict["summary"]


def test_overlapping_claims_are_not_a_conflict():
    """Two methods pointing at parts of one region agree about where the interface is."""
    t = _transcript(_partner("P12345", [[10, 20]]),
                    _annotation("P12345", [{"start": 15, "end": 140, "type": "Domain"}]))
    assert debate.detect_conflict(t, "P12345") is None


def test_one_source_alone_is_not_a_conflict():
    assert debate.detect_conflict(_transcript(_partner("P12345", [[10, 20]])), "P12345") is None


def test_a_pending_tool_result_contributes_no_claim():
    t = _transcript({"tool": "get_partner_interfaces", "args": {},
                     "result": {"uniprot": "P12345", "status": "pending", "reason": "no data"}},
                    _annotation("P12345", [{"start": 100, "end": 140, "type": "Domain"}]))
    assert debate.detect_conflict(t, "P12345") is None


def test_claims_for_another_protein_are_not_mixed_in():
    t = _transcript(_partner("P99999", [[10, 20]]),
                    _annotation("P12345", [{"start": 100, "end": 140, "type": "Domain"}]))
    assert debate.detect_conflict(t, "P12345") is None


@pytest.mark.parametrize("note", ["DISORDERED: no fixed structure is recorded here.",
                                  "A DIFFERENT PARTNER's binding site (NUDT15)."])
def test_an_annotation_marked_as_not_supporting_an_interface_is_not_a_claim(note):
    """A disordered region, or another partner's site, is not this pair's evidence - so it
    cannot be one side of a conflict about this pair's interface."""
    t = _transcript(_partner("P12345", [[10, 20]]),
                    _annotation("P12345", [{"start": 100, "end": 140, "type": "Region",
                                            "what_this_supports": note}]))
    assert debate.detect_conflict(t, "P12345") is None


# --- the loop convenes it, and only on a conflict ------------------------------------------
def _run_case(monkeypatch, transcript_actions, calls):
    """Drive the wiring directly: _loop's tail is what convenes the debate."""
    monkeypatch.setattr(debate, "run", lambda conflict: calls.append(conflict) or {"ok": True})


def test_no_conflict_means_no_debate(monkeypatch):
    calls = []
    monkeypatch.setattr(debate, "run", lambda c: calls.append(c) or {})
    t = _transcript(_partner("P12345", [[10, 20]]))
    assert debate.detect_conflict(t, "P12345") is None
    assert calls == []


def test_the_loop_calls_the_debate_and_puts_the_verdict_in_the_result(monkeypatch, fake_llm):
    """The whole point of the round: the loop calls it, rather than asking the model to."""
    case = cases.find_case("fat10_mad2")
    seen = {}

    def fake_detect(transcript, accession, summary=None, **kw):
        return {"uniprot": accession, "summary": "md says 160-165, annotation says 6-81",
                "sides": [{"source_kind": "md", "label": "MD", "range": "160-165",
                           "residues": ["160-165"], "provenance": "this run"},
                          {"source_kind": "annotation", "label": "UniProt", "range": "6-81",
                           "residues": ["6-81"], "provenance": "UniProt"}]} \
            if accession == case.uniprot_a else None

    def fake_run(conflict):
        seen["conflict"] = conflict
        return {"contradicts_literature_expectation": True, "reasoning": "weighed both"}

    monkeypatch.setattr(debate, "detect_conflict", fake_detect)
    monkeypatch.setattr(debate, "run", fake_run)

    def submit(msgs):
        return "done", [("submit_adjudication", {
            "consensus_interface": ["I163"], "disputed": [], "confidence": 0.3,
            "reasoning": "r", "predicted_regions": [{"uniprot": case.uniprot_a,
                                                     "start": 160, "end": 165}]})]
    monkeypatch.setattr("agent.run_agent.make_client", lambda: fake_llm([submit]))
    result, transcript = run_agent.run(case.goal, case=case, verbose=False)

    assert seen["conflict"]["uniprot"] == case.uniprot_a
    assert result["debate"][0]["verdict"]["contradicts_literature_expectation"] is True
    # and it reaches the record the report is built from
    assert any(a["tool"] == "convene_debate"
               for e in transcript for a in (e.get("actions") or []))


def test_the_loop_holds_no_debate_when_nothing_conflicts(monkeypatch, fake_llm):
    case = cases.find_case("fat10_mad2")
    calls = []
    monkeypatch.setattr(debate, "detect_conflict", lambda *a, **k: None)
    monkeypatch.setattr(debate, "run", lambda c: calls.append(c) or {})

    def submit(msgs):
        return "done", [("submit_adjudication", {
            "consensus_interface": ["I163"], "disputed": [], "confidence": 0.3, "reasoning": "r",
            "predicted_regions": [{"uniprot": case.uniprot_a, "start": 160, "end": 165}]})]
    monkeypatch.setattr("agent.run_agent.make_client", lambda: fake_llm([submit]))
    result, _ = run_agent.run(case.goal, case=case, verbose=False)
    assert calls == []
    assert "debate" not in result


def test_a_debate_that_cannot_be_held_degrades_to_pending(monkeypatch, fake_llm):
    """An unreachable judge must not lose the run: it is recorded like any other pending."""
    case = cases.find_case("fat10_mad2")
    monkeypatch.setattr(debate, "detect_conflict", lambda t, acc, summary=None, **kw: {
        "uniprot": acc, "summary": "s",
        "sides": [{"source_kind": "md", "label": "a", "range": "1-2", "residues": ["1-2"],
                   "provenance": "p"},
                  {"source_kind": "annotation", "label": "b", "range": "9-9",
                   "residues": ["9"], "provenance": "p"}]} if acc == case.uniprot_a else None)

    def boom(conflict):
        raise ConnectionError("judge unreachable")
    monkeypatch.setattr(debate, "run", boom)

    def submit(msgs):
        return "done", [("submit_adjudication", {
            "consensus_interface": [], "disputed": [], "confidence": 0.3, "reasoning": "r",
            "predicted_regions": [{"uniprot": case.uniprot_a, "start": 160, "end": 165}]})]
    monkeypatch.setattr("agent.run_agent.make_client", lambda: fake_llm([submit]))
    result, _ = run_agent.run(case.goal, case=case, verbose=False)
    verdict = result["debate"][0]["verdict"]
    assert verdict["status"] == "pending" and verdict["real"] is False
    assert "ConnectionError" in verdict["note"]


# --- UniProt unreachable: pending, never a substituted boundary ----------------------------
def test_domains_are_pending_when_uniprot_cannot_be_reached(monkeypatch):
    monkeypatch.setattr("agent.tools._uniprot_features",
                        lambda acc: (_ for _ in ()).throw(ConnectionError("down")))
    got = debate.domains_for("P12345")
    assert got["status"] == "pending" and got["real"] is False
    assert "ConnectionError" in got["reason"]
    assert "domains" not in got, "no boundary may be substituted when UniProt is unreachable"


def test_domains_are_pending_when_uniprot_has_no_features(monkeypatch):
    monkeypatch.setattr("agent.tools._uniprot_features", lambda acc: {"features": []})
    assert debate.domains_for("P12345")["status"] == "pending"


def test_the_bundle_survives_unreachable_domains(monkeypatch):
    """The debate still runs without domain labels rather than on invented ones."""
    monkeypatch.setattr("agent.tools._uniprot_features",
                        lambda acc: (_ for _ in ()).throw(ConnectionError("down")))
    facts = debate.evidence_bundle({"uniprot": "P12345", "summary": "s", "sides": [
        {"source_kind": "md", "residues": ["I163"], "provenance": "p"},
        {"source_kind": "annotation", "range": "6-81", "provenance": "q"}]})
    assert len(facts["sides"]) == 2
    assert facts["sides"][0]["domain_of_each_claimed_residue"] == \
        "pending - domain boundaries unavailable"


def test_debate_module_has_no_hardcoded_domain_table():
    assert not hasattr(debate, "DOMAINS")


# --- roles come from the data ---------------------------------------------------------------
def test_roles_are_named_after_each_sides_evidence(monkeypatch):
    monkeypatch.setattr("agent.tools._uniprot_features", lambda acc: {"features": []})
    facts = debate.evidence_bundle({"uniprot": "P12345", "summary": "s", "sides": [
        {"source_kind": "partner", "range": "10-20", "provenance": "PDBe"},
        {"source_kind": "literature", "range": "100-140", "provenance": "PMID 1"}]})
    roles = [s["role"] for s in facts["sides"]]
    assert roles == ["Partner-interface advocate", "Literature advocate"]
    assert "MD" not in " ".join(roles), "a pair with no MD must not get an MD advocate"


def test_two_sides_are_required(monkeypatch):
    monkeypatch.setattr(debate, "make_client", lambda: pytest.fail("must not call the model"))
    got = debate.run({"uniprot": "P12345", "summary": "s",
                      "sides": [{"source_kind": "md", "residues": ["1"], "provenance": "p"}]})
    assert got["status"] == "pending"


# --- the judge reports the contradiction; it does not crown a winner -------------------------
def test_the_judge_prompt_forbids_declaring_a_winner():
    """Not by the word "winner" - by the structure that makes crowning one impossible: it is
    told there is no ground-truth complex, and asked to recommend a test instead of a verdict."""
    low = debate.JUDGE.lower()
    assert "no experimental ground-truth" in low or "not ground truth" in low
    assert "recommend" in low
    for key in ("contradicts_literature_expectation", "true_interface_experimentally_known"):
        assert key in debate.JUDGE, f"the judge must separate the two questions via {key}"


def test_the_judge_is_asked_to_separate_contradiction_from_truth():
    """The FAT10-MAD2 conclusion depends on this: a contradiction is a fact, which side is
    right is unknown. The judge must be asked for both, separately."""
    low = debate.JUDGE.lower()
    assert "confidence_in_contradiction" in low
    assert "confidence_in_which_side_is_right" in low


# --- agreement is measured, not assumed from one residue touching ---------------------------
def test_one_residue_touching_is_not_agreement():
    """MD occupancy and a partner face are both scattered across a protein, so some incidental
    overlap is near-certain. Requiring strict disjointness would find no conflict at all."""
    md = [(31, 31), (60, 60), (97, 97), (135, 138), (159, 165)]
    partner = [(27, 27), (55, 55), (58, 58), (60, 62), (64, 65), (70, 70)]
    assert debate.agreement(md, partner) < debate.MIN_OVERLAP


def test_a_claim_sitting_inside_the_other_is_agreement():
    """HRAS: the partner face covers 24-42, the annotated effector region is 32-40. Both point
    at the same place, so there is nothing to debate."""
    assert debate.agreement([(24, 42)], [(32, 40)]) == 1.0


def test_agreement_is_measured_against_the_smaller_claim():
    # 10 shared residues; the smaller claim is 10 long, so this is full agreement, not 10/200
    assert debate.agreement([(1, 200)], [(50, 59)]) == 1.0


def test_disjoint_claims_have_zero_agreement():
    assert debate.agreement([(1, 10)], [(50, 59)]) == 0.0


def test_the_threshold_is_a_parameter_so_its_effect_can_be_measured():
    t = _transcript(_partner("P12345", [[10, 20]]),
                    _annotation("P12345", [{"start": 18, "end": 140, "type": "Domain"}]))
    # 3 of 11 shared = 0.27: a conflict at 0.5, agreement at 0.25
    assert debate.detect_conflict(t, "P12345", min_overlap=0.5) is not None
    assert debate.detect_conflict(t, "P12345", min_overlap=0.25) is None


def test_md_scores_are_not_attributed_to_the_other_protein():
    """The MD result carries no accession. Without md_for, FAT10's occupancies were counted as
    MAD2's evidence too - a claim MAD2 has nothing to support."""
    t = _transcript({"tool": "get_md_interface_scores", "args": {},
                     "result": {"method": "MD", "occupancy": {"I163": 0.9, "C162": 0.8}}})
    assert [c["source_kind"] for c in debate.collect_claims(t, "O15205", md_for="O15205")] == ["md"]
    assert debate.collect_claims(t, "Q13257", md_for="O15205") == []


def test_without_md_for_the_scores_are_not_restricted():
    """A case with no md_scores file cannot mis-attribute anything, so the filter stays off."""
    t = _transcript({"tool": "get_md_interface_scores", "args": {},
                     "result": {"method": "MD", "occupancy": {"I163": 0.9}}})
    assert len(debate.collect_claims(t, "ANY", md_for=None)) == 1
