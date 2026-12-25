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
    assert sel.MIN_AREA == 500.0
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


def test_the_area_criterion_is_unevaluable_under_the_graph_api():
    """Pinned, not hidden. The PDBe graph API reports interface residues but no interface
    area, so criterion (e) of section 11.2 cannot be computed from the current source. The
    expansion is parked (results/blocked.md), so the rule is not amended here - amending it
    would need its own commit and a re-run of the whole selection. This test exists so the
    gap cannot be forgotten: if an area ever appears again, it will fail and say so."""
    ev = _evidence()
    if ev.get("interface_source") != "pdbe-graph-api":
        pytest.skip("evidence was not built from the graph API")
    assert all(c.get("int_area") is None for c in ev["cases"].values()), \
        "an area is available again - re-enable criterion (e) in a commit of its own"
    assert all(c.get("pisa_interface_id") is None for c in ev["cases"].values())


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
