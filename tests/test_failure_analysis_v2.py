"""Tests for the per-miss failure analysis (step 0 of the verdict-repair round)."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import run_failure_analysis_v2 as fa                                        # noqa: E402
from agent.scoring import MAX_SPAN_RATIO, RECALL_MIN                        # noqa: E402


def test_intervals_merges_touching_ranges_and_keeps_gaps():
    regions = [{"uniprot": "P1", "start": 10, "end": 20},
               {"uniprot": "P1", "start": 21, "end": 25},
               {"uniprot": "P1", "start": 40, "end": 45},
               {"uniprot": "P2", "start": 1, "end": 5}]
    assert fa.intervals(regions, "P1") == [(10, 25), (40, 45)]
    assert fa.intervals(regions, "P2") == [(1, 5)]


def test_intervals_drops_unreadable_entries():
    regions = [{"uniprot": "P1", "start": "x", "end": 5}, {"uniprot": "P1"},
               {"uniprot": "P1", "start": 9, "end": 3}, "not a dict",
               {"uniprot": "P1", "start": 7, "end": 9}]
    assert fa.intervals(regions, "P1") == [(7, 9)]


def test_true_intervals_splits_a_scattered_interface():
    assert fa.true_intervals([5, 6, 7, 20, 21, 50]) == [(5, 7), (20, 21), (50, 50)]


def _sc(recall, length, span):
    return {"recall": recall, "predicted_length": length, "true_span": span,
            "hit": recall >= RECALL_MIN and length <= MAX_SPAN_RATIO * span}


def test_span_exceeded_is_named_when_recall_passes_but_the_region_is_too_wide():
    cls, reason = fa.classify({"predicted_regions": [1]}, "P1", _sc(1.0, 68, 16), [(70, 137)])
    assert cls == "span_exceeded"
    assert "4.25x" in reason and "recall 1.000 passes" in reason


def test_range_shift_is_named_when_the_span_fits_but_recall_does_not():
    cls, reason = fa.classify({"predicted_regions": [1]}, "P1", _sc(0.342, 15, 229),
                              [(119, 133)])
    assert cls == "range_shift"
    assert "within the span limit" in reason


def test_both_guards_failing_is_reported_as_both():
    cls, reason = fa.classify({"predicted_regions": [1]}, "P1", _sc(0.1, 500, 20), [(1, 500)])
    assert cls == "span_exceeded" and "both guards failed" in reason


def test_an_errored_run_is_a_parse_failure():
    cls, reason = fa.classify({"error": "Timeout"}, "P1", _sc(0, 0, 10), [])
    assert cls == "parse_failure" and "errored" in reason


def test_a_submission_with_no_region_for_this_protein_is_no_evidence():
    cls, _ = fa.classify({"predicted_regions": [{"uniprot": "OTHER", "start": 1, "end": 2}]},
                         "P1", _sc(0, 0, 10), [])
    assert cls == "no_evidence"


def test_an_unreadable_entry_naming_this_protein_is_a_parse_failure():
    cls, reason = fa.classify({"predicted_regions": [{"uniprot": "P1", "start": "a", "end": "b"}]},
                              "P1", _sc(0, 0, 10), [])
    assert cls == "parse_failure" and "could not read" in reason


# --- the feature-origin check -------------------------------------------------------------
FEATURES = [{"type": "Domain", "description": "RBD", "start": 56, "end": 131},
            {"type": "Motif", "description": "BH3", "start": 74, "end": 88},
            {"type": "Motif", "description": "BH1", "start": 117, "end": 136}]


def test_a_verbatim_feature_range_is_identified():
    out = fa.feature_origin("P1", [(56, 131)], FEATURES)
    assert out["verdict"] == "copied a UniProt feature range verbatim"
    assert any("RBD" in f for f in out["features"])


def test_an_enclosing_span_over_several_features_is_identified():
    out = fa.feature_origin("P1", [(74, 136)], FEATURES)
    assert out["verdict"] == "merged several UniProt features into one enclosing interval"
    assert len(out["features"]) == 2


def test_an_unrelated_interval_is_not_blamed_on_the_feature_table():
    assert fa.feature_origin("P1", [(300, 320)], FEATURES)["verdict"] == \
        "does not match the UniProt feature table"


def test_no_features_is_reported_rather_than_guessed():
    assert fa.feature_origin("P1", [(1, 10)], [])["verdict"] == "no features to compare"


# --- the committed report ------------------------------------------------------------------
def test_the_committed_report_matches_the_committed_json():
    """Everything above the marker is generated and must match the JSON exactly; hand-written
    analysis below it is preserved across regenerations."""
    data = json.loads((ROOT / "results" / "failure_analysis_v2.json").read_text(encoding="utf-8"))
    committed = (ROOT / "results" / "failure_analysis_v2.md").read_text(encoding="utf-8")
    assert fa.APPEND_MARKER in committed
    assert committed.split(fa.APPEND_MARKER)[0] == fa.render(data).split(fa.APPEND_MARKER)[0]


def test_regenerating_preserves_the_hand_written_tail(tmp_path):
    data = json.loads((ROOT / "results" / "failure_analysis_v2.json").read_text(encoding="utf-8"))
    md = tmp_path / "failure_analysis_v2.md"
    md.write_text(fa.render(data) + "\n## Kept\n\nhand-written\n", encoding="utf-8")
    (tmp_path / "failure_analysis_v2.json").write_text(json.dumps(data), encoding="utf-8")
    fa.main(["--out", str(tmp_path), "--offline",
             "--benchmark", "results/benchmark.json"])
    assert "hand-written" in md.read_text(encoding="utf-8")


def test_the_classes_account_for_every_verdict():
    data = json.loads((ROOT / "results" / "failure_analysis_v2.json").read_text(encoding="utf-8"))
    assert sum(data["counts"].values()) == data["verdicts_total"]
    assert len(data["misses"]) == data["verdicts_total"] - data["counts"].get("none", 0)


def test_no_rederived_verdict_disagrees_with_the_recorded_one():
    """If this fails the scorer and the stored benchmark have drifted apart; that is a real
    problem, not a reason to relax the test."""
    data = json.loads((ROOT / "results" / "failure_analysis_v2.json").read_text(encoding="utf-8"))
    assert data["discrepancies"] == []
