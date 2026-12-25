"""The submission guard: an unscorable or annotation-shaped predicted_regions is sent back.

Step 0 measured why this exists: 6 of 9 missed protein-level verdicts were a UniProt
annotation submitted as the interface, and every span_exceeded miss had recall >= 0.867 -
the agent found the interface and then widened it at the submission step.

The guard never supplies residues and never sees the ground truth. Its only outside input is
the UniProt feature table the agent was already shown.
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent import cases, run_agent                                          # noqa: E402
from agent.tools import check_predicted_regions                             # noqa: E402

CASE = SimpleNamespace(uniprot_a="P01112", uniprot_b="P04049")
FEATURES = {"P04049": [{"type": "Domain", "description": "RBD", "start": 56, "end": 131},
                       {"type": "Motif", "description": "BH3", "start": 74, "end": 88},
                       {"type": "Motif", "description": "BH1", "start": 117, "end": 136}]}
GOOD = [{"uniprot": "P01112", "start": 21, "end": 50},
        {"uniprot": "P04049", "start": 57, "end": 90}]


def test_a_well_formed_submission_passes():
    assert check_predicted_regions(GOOD, CASE, FEATURES) is None


def test_several_segments_for_one_protein_pass():
    """Multi-segment is the behaviour the guard is trying to encourage, so it must not trip."""
    regions = GOOD + [{"uniprot": "P04049", "start": 100, "end": 105}]
    assert check_predicted_regions(regions, CASE, FEATURES) is None


@pytest.mark.parametrize("bad", [None, [], {}, {"P04049": "57-90"}, "57-90", 42])
def test_anything_that_is_not_a_non_empty_list_is_rejected(bad):
    msg = check_predicted_regions(bad, CASE, FEATURES)
    assert msg and "must be a non-empty ARRAY" in msg


def test_the_shape_complaint_names_the_prose_form_the_model_actually_produced():
    """A real run submitted {"P04049": "57-90 (Ras-binding domain, RBD)"}; the error has to be
    specific enough that the model can see what was wrong with it."""
    msg = check_predicted_regions({"P04049": "57-90 (Ras-binding domain)"}, CASE, FEATURES)
    assert "dict keyed by accession" in msg or "prose" in msg


def test_a_missing_protein_is_rejected_and_named():
    msg = check_predicted_regions([GOOD[0]], CASE, FEATURES)
    assert msg and "P04049" in msg


def test_unreadable_start_end_is_rejected_and_named():
    regions = [GOOD[0], {"uniprot": "P04049", "start": "fifty-seven", "end": "ninety"}]
    msg = check_predicted_regions(regions, CASE, FEATURES)
    assert msg and "could not be read" in msg and "P04049" in msg


def test_a_region_equal_to_a_uniprot_domain_is_rejected():
    """RAF1 56-131 in all three runs was exactly Domain RBD 56-131."""
    regions = [GOOD[0], {"uniprot": "P04049", "start": 56, "end": 131}]
    msg = check_predicted_regions(regions, CASE, FEATURES)
    assert msg and "RBD" in msg and "sits INSIDE" in msg


def test_one_region_spanning_several_motifs_is_rejected():
    """BAK 70-137 was the enclosing span over BH3 and BH1."""
    regions = [GOOD[0], {"uniprot": "P04049", "start": 74, "end": 136}]
    msg = check_predicted_regions(regions, CASE, FEATURES)
    assert msg and "several separate" in msg and "own entry" in msg


def test_without_a_feature_table_only_the_shape_is_checked():
    """No network, no features: the guard must not invent a reason to reject."""
    regions = [GOOD[0], {"uniprot": "P04049", "start": 56, "end": 131}]
    assert check_predicted_regions(regions, CASE, None) is None


def test_the_guard_never_looks_at_the_ground_truth():
    """Checked on the code, not the docstring - the docstring says it does not."""
    import ast
    import inspect
    tree = ast.parse(inspect.getsource(check_predicted_regions).lstrip())
    body = ast.get_docstring(tree.body[0])
    stripped = ast.unparse(ast.Module(body=tree.body[0].body[1:] if body else tree.body[0].body,
                                      type_ignores=[]))
    for forbidden in ("ground_truth", "interface_residues", "truth"):
        assert forbidden not in stripped


# --- the loop's behaviour -----------------------------------------------------------------
def _submit(regions):
    return lambda m: ("done", [("submit_adjudication", {
        "consensus_interface": [], "disputed": [], "confidence": 0.5, "reasoning": "r",
        "predicted_regions": regions})])


def test_the_loop_sends_an_unscorable_submission_back_then_accepts_the_retry(fake_llm):
    case = cases.find_case("mdm2_p53")
    good = [{"uniprot": case.uniprot_a, "start": 11, "end": 25},
            {"uniprot": case.uniprot_b, "start": 30, "end": 45}]
    client = fake_llm([_submit([]), _submit(good)])
    result, transcript = run_agent.run(case.goal, verbose=False, case=case)
    assert result["predicted_regions"] == good
    rejected = [a for e in transcript for a in e["actions"] if a.get("rejected")]
    assert len(rejected) == 1 and "must be a non-empty ARRAY" in rejected[0]["rejected"]
    sent_back = [json.loads(m["content"]) for m in client.requests[-1]["messages"]
                 if m.get("role") == "tool" and m["content"].startswith("{")]
    assert any("rejected:" in str(m.get("error", "")) for m in sent_back)


def test_the_loop_stops_asking_after_the_limit_and_keeps_the_answer(fake_llm):
    """It must never fill the regions in itself, and never loop forever."""
    case = cases.find_case("mdm2_p53")
    fake_llm([_submit([]), _submit([]), _submit([]), _submit([])])
    result, transcript = run_agent.run(case.goal, verbose=False, case=case)
    assert result["predicted_regions"] == []
    assert result["regions_unscorable"]
    rejected = [a for e in transcript for a in e["actions"] if a.get("rejected")]
    assert len(rejected) == run_agent.MAX_REGION_RESUBMITS


def test_the_v1_case_is_not_touched_by_this_guard(fake_llm):
    """FAT10-MAD2 submits no predicted_regions at all and must still end normally."""
    fake_llm([lambda m: ("done", [("submit_adjudication", {
        "consensus_interface": ["I163"], "disputed": [], "confidence": 0.5,
        "reasoning": "r"})])])
    result, transcript = run_agent.run("adjudicate FAT10-MAD2", verbose=False)
    assert result["consensus_interface"] == ["I163"]
    assert not [a for e in transcript for a in e["actions"] if a.get("rejected")]


# --- step 1b: the feature table says what each annotation can support ----------------------
from agent.tools import annotate_features                                   # noqa: E402

PAIR = ("PCNA", "CDN1A", "P12004", "P38936")


def test_a_disordered_region_is_marked_as_not_evidence_of_an_interface():
    """CCNA2 submitted Disordered 26-45 and 55-75 while the true interface is 173-317."""
    out = annotate_features([{"type": "Region", "description": "Disordered",
                              "start": 26, "end": 45}], PAIR)
    assert "DISORDERED" in out[0]["what_this_supports"]
    assert "not evidence" in out[0]["what_this_supports"]


def test_another_partners_binding_site_is_named_as_such():
    """P12004's only annotation is Interaction with NUDT15 7-100, and the submitted 41-47 sat
    inside it."""
    out = annotate_features([{"type": "Region", "description": "Interaction with NUDT15",
                              "start": 7, "end": 100}], PAIR)
    note = out[0]["what_this_supports"]
    assert "DIFFERENT PARTNER" in note and "NUDT15" in note


def test_an_interaction_region_naming_this_pair_is_not_called_a_different_partner():
    out = annotate_features([{"type": "Region", "description": "Interaction with CDN1A",
                              "start": 7, "end": 100}], PAIR)
    assert "DIFFERENT PARTNER" not in out[0]["what_this_supports"]


def test_a_domain_is_marked_as_a_container_for_the_interface():
    out = annotate_features([{"type": "Domain", "description": "RBD", "start": 56, "end": 131}],
                            PAIR)
    assert "INSIDE" in out[0]["what_this_supports"]


def test_the_ranges_are_never_altered():
    """It explains the annotations; it must not change them."""
    feats = [{"type": "Domain", "description": "RBD", "start": 56, "end": 131},
             {"type": "Region", "description": "Disordered", "start": 26, "end": 45}]
    out = annotate_features(feats, PAIR)
    assert [(f["type"], f["description"], f["start"], f["end"]) for f in out] == \
           [(f["type"], f["description"], f["start"], f["end"]) for f in feats]


def test_an_empty_or_missing_feature_list_is_handled():
    assert annotate_features(None, PAIR) == [] and annotate_features([], PAIR) == []
