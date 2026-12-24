"""T10 - the majority consensus. Offline; no model is called."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent import consistency, scoring  # noqa: E402


def R(acc, start, end):
    return {"uniprot": acc, "start": start, "end": end}


def test_a_residue_held_by_a_majority_is_kept():
    samples = [[R("P1", 10, 20)], [R("P1", 10, 20)], [R("P1", 50, 60)]]
    assert consistency.consensus_regions(samples) == [R("P1", 10, 20)]


def test_a_residue_held_by_exactly_half_is_not_a_majority():
    samples = [[R("P1", 10, 20)], [R("P1", 50, 60)]]
    assert consistency.consensus_regions(samples) == []


def test_the_consensus_is_the_interval_spanning_the_majority_residues():
    """Two of three agree on 10-20 and two of three on 30-35: the interval spans both."""
    samples = [[R("P1", 10, 20), R("P1", 30, 35)],
               [R("P1", 10, 20), R("P1", 30, 35)],
               [R("P1", 90, 99)]]
    assert consistency.consensus_regions(samples) == [R("P1", 10, 35)]


def test_each_protein_gets_its_own_consensus():
    samples = [[R("P1", 1, 5), R("P2", 100, 110)],
               [R("P1", 1, 5), R("P2", 200, 210)],
               [R("P1", 1, 5), R("P2", 100, 110)]]
    assert consistency.consensus_regions(samples) == [R("P1", 1, 5), R("P2", 100, 110)]


def test_a_sample_that_answered_for_only_one_protein_does_not_vote_against_the_other():
    """Otherwise one abstention would sink a protein two others agreed on."""
    samples = [[R("P1", 1, 5), R("P2", 10, 20)], [R("P1", 1, 5), R("P2", 10, 20)],
               [R("P1", 1, 5)]]
    out = {r["uniprot"]: (r["start"], r["end"]) for r in consistency.consensus_regions(samples)}
    assert out == {"P1": (1, 5), "P2": (10, 20)}


def test_total_disagreement_reports_nothing_rather_than_the_union():
    """A union of three disjoint guesses is an interval no sample held."""
    samples = [[R("P1", 1, 5)], [R("P1", 50, 55)], [R("P1", 100, 105)]]
    assert consistency.consensus_regions(samples) == []


def test_a_single_sample_is_its_own_consensus():
    assert consistency.consensus_regions([[R("P1", 6, 81)]]) == [R("P1", 6, 81)]


@pytest.mark.parametrize("samples", [[], [None], [[]], [None, None]])
def test_no_usable_sample_yields_no_consensus(samples):
    assert consistency.consensus_regions(samples) == []


def test_malformed_regions_are_skipped_the_way_scoring_skips_them():
    samples = [[{"uniprot": "P1"}, R("P1", 10, 20)], [R("P1", 10, 20)],
               [{"uniprot": "P1", "start": "x", "end": 5}, R("P1", 10, 20)]]
    assert consistency.consensus_regions(samples) == [R("P1", 10, 20)]


def test_a_backwards_range_is_ignored_by_both_this_and_scoring():
    assert consistency.consensus_regions([[R("P1", 20, 10)]] * 3) == []
    assert scoring._residues([R("P1", 20, 10)], "P1") == set()


def test_the_consensus_feeds_the_unchanged_scoring_rule():
    """T10 must not touch agent/scoring.py; the consensus is scored like any other answer."""
    samples = [[R("P1", 6, 81)], [R("P1", 6, 81)], [R("P1", 300, 400)]]
    cons = consistency.consensus_regions(samples)
    s = scoring.score_protein(cons, "P1", list(range(10, 60)))
    assert s["hit"] is True
    assert (scoring.RECALL_MIN, scoring.MAX_SPAN_RATIO) == (0.5, 2.0)


def test_agreement_reports_how_unanimous_the_samples_were():
    samples = [[R("P1", 10, 20)], [R("P1", 10, 20)], [R("P1", 15, 25)]]
    a = consistency.agreement(samples)["P1"]
    assert a["samples_answering"] == 3
    assert a["unanimous_fraction"] == pytest.approx(a["unanimous_residues"] / a["consensus_span"])
    assert 0.0 <= a["unanimous_fraction"] <= 1.0


def test_agreement_is_empty_when_there_is_no_consensus():
    assert consistency.agreement([[R("P1", 1, 5)], [R("P1", 90, 99)]]) == {}
