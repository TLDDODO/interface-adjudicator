"""The selection rule's implementation, tested offline.

The rule itself is docs/benchmark_design.md section 11, committed before any candidate was
looked at. These tests pin the parts of scripts/select_benchmark_cases.py that decide who is
admitted, so the rule cannot drift silently while it waits to be used - the expansion is
stopped on PISA's retired API (results/blocked.md), not on this code.
"""
from __future__ import annotations
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "docs/benchmark_evidence"))
spec = importlib.util.spec_from_file_location(
    "select_benchmark_cases", ROOT / "scripts/select_benchmark_cases.py")
sel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sel)


# --- accession normalisation: isoforms and PRO_ chain ids are not separate proteins --------
def test_isoform_suffixes_collapse_to_the_base_accession():
    assert sel.normalise(["Q92918", "Q92918-2"]) == {"Q92918"}


def test_pro_chain_ids_are_not_accessions():
    """A PRO_ id is a processed-chain identifier. Counting one as a second protein would make
    a single-protein entry look like a heterodimer."""
    assert sel.normalise(["Q9NZQ7", "PRO_0000014553", "Q9NZQ7-3"]) == {"Q9NZQ7"}


def test_two_real_accessions_are_kept():
    assert sel.normalise(["P01112", "P04049"]) == {"P01112", "P04049"}


def test_missing_or_empty_accessions_are_tolerated():
    assert sel.normalise(None) == set()
    assert sel.normalise([]) == set()


@pytest.mark.parametrize("acc", ["P01112", "Q00987", "A0A0B4J2D5"])
def test_accession_shapes_uniprot_uses_are_recognised(acc):
    assert sel.normalise([acc]) == {acc}


# --- the thresholds are the ones the rule states, and admit the existing five --------------
def test_thresholds_match_the_committed_rule():
    assert (sel.MIN_LEN, sel.MAX_LEN) == (50, 1000)
    assert sel.MIN_INTERFACE_RESIDUES == 10
    assert sel.MAX_RESOLUTION == 3.0
    assert sel.MAX_PER_ACCESSION == 2
    assert sel.MAX_PER_FAMILY == 5


def _evidence():
    import json
    return json.loads((ROOT / "docs/benchmark_evidence/evidence.json").read_text(encoding="utf-8"))


def test_every_evaluable_threshold_admits_all_five_existing_cases():
    """A rule that excluded a case already in the benchmark would be fitted to something.
    Measured values from docs/benchmark_evidence/evidence.json. Criterion (e), interface area,
    is checked only where an area exists - see the test below for why it may not."""
    ev = _evidence()
    for pdb, case in ev["cases"].items():
        res = case.get("resolution")
        assert res is None or res <= sel.MAX_RESOLUTION, f"{pdb} resolution excluded"
        if case.get("int_area") is not None:
            assert case["int_area"] >= sel.MIN_AREA, f"{pdb} area excluded"
        for acc, p in case["proteins"].items():
            assert sel.MIN_LEN <= p["length"] <= sel.MAX_LEN, f"{pdb} {acc} length excluded"
            assert p["n_interface_residues"] >= sel.MIN_INTERFACE_RESIDUES, \
                f"{pdb} {acc} interface size excluded"


def test_criterion_e_is_gone_and_no_substitute_was_invented():
    """Section 11.2.1: the area floor was removed because the graph API reports no area, and
    deliberately NOT replaced by a made-up threshold. A number with no measurement behind it
    would be worse than the stated weakness."""
    assert not hasattr(sel, "MIN_AREA"), "criterion (e) was removed in section 11.2.1"
    src = (ROOT / "scripts/select_benchmark_cases.py").read_text(encoding="utf-8")
    assert "interface area below" not in src
    for invented in ("MIN_BSA", "MIN_CONTACT_AREA", "MIN_BURIED"):
        assert invented not in src, f"{invented} looks like a substitute threshold"


def test_an_area_reappearing_is_flagged_rather_than_silently_ignored():
    """If PISA returns or another endpoint publishes buried surface area, criterion (e)
    should be restored in its own commit with the whole selection re-run. This fails and says
    so rather than letting the area sit unused."""
    ev = _evidence()
    if ev.get("interface_source") != "pdbe-graph-api":
        pytest.skip("evidence was not built from the graph API")
    assert all(c.get("int_area") is None for c in ev["cases"].values()), \
        "an area is available again - restore criterion (e) in a commit of its own"


def test_the_selector_measures_interfaces_the_same_way_the_truth_is_built():
    """Criterion (f) must be evaluated by the code that builds the ground truth, or a
    candidate could be admitted on a count the truth would not agree with."""
    src = (ROOT / "scripts/select_benchmark_cases.py").read_text(encoding="utf-8")
    assert "graph_interface" in src
    assert "E.interface(" not in src, "the retired PISA path cannot evaluate criterion (f)"


def test_every_threshold_margin_is_positive_under_the_committed_truth(capsys):
    """The thresholds were calibrated against a ground truth that has since lost 26% of its
    residues. A rule that excludes a case from its own set is broken, so this runs the same
    check the design doc cites and fails if any margin went negative."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "check_selection_thresholds", ROOT / "scripts/check_selection_thresholds.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    got = mod.check(_evidence())
    assert got["ok"], f"the rule excludes its own cases: {got['excluded']}"
    tight = [r for r in got["rows"] if r["margin"] is not None and r["margin"] <= 1]
    # Criterion (f) is expected to be the tight one: 11 residues against a floor of 10.
    assert any(r["criterion"] == "f" for r in tight), \
        "criterion (f) is no longer the tightest - recheck section 11.2.2"


def test_the_interface_residue_floor_still_admits_all_five():
    """The graph API's sets are smaller, so this is the criterion most likely to start
    excluding an existing case. It does not: the smallest is still above the floor."""
    ev = _evidence()
    smallest = min(p["n_interface_residues"]
                   for c in ev["cases"].values() for p in c["proteins"].values())
    assert smallest >= sel.MIN_INTERFACE_RESIDUES, \
        f"smallest interface is now {smallest}, below the floor of {sel.MIN_INTERFACE_RESIDUES}"


def test_the_five_existing_pairs_are_the_ones_excluded_as_duplicates():
    ev_pairs = {frozenset(p) for p in sel.EXISTING}
    assert len(ev_pairs) == 5
    assert frozenset(("P01112", "P04049")) in sel.EXISTING_PAIRS
    import json
    ev = json.loads((ROOT / "docs/benchmark_evidence/evidence.json").read_text(encoding="utf-8"))
    for case in ev["cases"].values():
        assert frozenset(case["proteins"]) in sel.EXISTING_PAIRS


# --- the walk order is deterministic and has nothing to do with scores ---------------------
def test_the_candidate_query_sorts_by_pdb_id_ascending(monkeypatch):
    """Section 11.4: the ordering key must be deterministic and unrelated to how any case
    scores. If this ever stops being pdb_id asc, the selection is no longer reproducible."""
    seen = []

    def fake_get(url):
        seen.append(url)
        return '{"response": {"docs": []}}'
    monkeypatch.setattr(sel.E, "get", fake_get)
    list(sel.candidates(rows=10))
    assert seen, "no query was issued"
    assert "sort=pdb_id+asc" in seen[0] or "sort=pdb_id%20asc" in seen[0]


def test_entities_of_one_entry_are_grouped_into_one_candidate(monkeypatch):
    """The search returns one row per entity, so an entry appears several times. Without
    grouping, a two-protein entry looks like two one-protein entries."""
    pages = [
        '{"response": {"docs": ['
        '{"pdb_id": "1abc", "uniprot_accession": ["P01112"], "resolution": 2.0},'
        '{"pdb_id": "1abc", "uniprot_accession": ["P04049"], "resolution": 2.0},'
        '{"pdb_id": "1abd", "uniprot_accession": ["Q00987"], "resolution": 2.0}]}}',
        '{"response": {"docs": []}}']
    monkeypatch.setattr(sel.E, "get", lambda url: pages.pop(0))
    got = list(sel.candidates(rows=10))
    assert [p for p, _, _ in got] == ["1ABC", "1ABD"]
    assert got[0][1] == {"P01112", "P04049"}
    assert got[1][1] == {"Q00987"}


# --- a case is never dropped for scoring badly --------------------------------------------
def test_no_rejection_reason_mentions_a_score():
    """Section 11.4 forbids dropping a case because the agent does badly on it. The reasons
    the selector can record are the only reasons it can reject, so none may be about scores."""
    import ast
    tree = ast.parse((ROOT / "scripts/select_benchmark_cases.py").read_text(encoding="utf-8"))
    reasons = [n.value for n in ast.walk(tree)
               if isinstance(n, ast.Constant) and isinstance(n.value, str)
               and n.value.startswith(("not ", "an ", "a ", "sequence", "interface", "no ",
                                       "fewer", "pair"))]
    assert reasons, "no rejection reasons found to check"
    for r in reasons:
        low = r.lower()
        for banned in ("score", "accuracy", "hit", "recall", "performs", "badly"):
            assert banned not in low, f"rejection reason mentions {banned!r}: {r!r}"
