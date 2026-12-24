"""T4 - benchmark failure classification.

Every protein-level verdict is attributed to a cause. The analysis adds no behaviour and
must not change a score; it only reads results/benchmark.json.
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import run_failure_analysis as fa  # noqa: E402

from agent.scoring import MAX_SPAN_RATIO, RECALL_MIN  # noqa: E402


def _run(regions, error=None, run=1):
    return {"arm": "agent", "error": error, "predicted_regions": regions, "run": run}


def _pp(hit, recall, predicted_length, true_span):
    return {"hit": hit, "recall": recall, "predicted_length": predicted_length,
            "true_span": true_span}


def test_a_hit_is_attributed_to_no_failure():
    regions = [{"uniprot": "P1", "start": 10, "end": 20}]
    assert fa.classify(_run(regions), "P1", _pp(True, 0.9, 11, 12)) == "none"


def test_recall_below_the_threshold_inside_the_span_limit_is_a_range_shift():
    regions = [{"uniprot": "P1", "start": 10, "end": 20}]
    got = fa.classify(_run(regions), "P1", _pp(False, RECALL_MIN - 0.1, 11, 100))
    assert got == "range_shift"


def test_a_region_longer_than_the_span_limit_is_span_exceeded_even_with_perfect_recall():
    regions = [{"uniprot": "P1", "start": 1, "end": 200}]
    # predicted_length 200 > MAX_SPAN_RATIO * 13
    got = fa.classify(_run(regions), "P1", _pp(False, 1.0, 200, 13))
    assert got == "span_exceeded"
    assert 200 > MAX_SPAN_RATIO * 13


def test_a_submission_with_no_region_for_this_protein_is_no_evidence():
    regions = [{"uniprot": "OTHER", "start": 10, "end": 20}]
    assert fa.classify(_run(regions), "P1", _pp(False, 0.0, 0, 50)) == "no_evidence"


def test_an_unreadable_entry_for_this_protein_is_a_parse_failure():
    # an entry naming this accession exists, but the scorer got no residues out of it
    regions = [{"uniprot": "P1", "start": "x", "end": None}]
    assert fa.classify(_run(regions), "P1", _pp(False, 0.0, 0, 50)) == "parse_failure"


@pytest.mark.parametrize("regions, error", [
    (None, None),                                   # nothing submitted
    ([{"uniprot": "P1", "start": 1, "end": 5}], "RuntimeError: boom"),
    ("not a list", None),
])
def test_a_failed_run_is_a_parse_failure(regions, error):
    assert fa.classify(_run(regions, error), "P1", _pp(False, 0.0, 5, 50)) == "parse_failure"


def test_every_class_is_one_of_the_declared_classes():
    data = json.loads((ROOT / "results" / "benchmark.json").read_text(encoding="utf-8"))
    a = fa.analyse(data)
    assert {v["class"] for v in a["verdicts"]} <= set(fa.CLASSES)


def test_the_counts_account_for_every_verdict():
    data = json.loads((ROOT / "results" / "benchmark.json").read_text(encoding="utf-8"))
    a = fa.analyse(data)

    expected = (data["runs_per_case"] * len(data["cases"]) * 2)      # runs x pairs x 2 proteins
    assert a["total_verdicts"] == expected == 30

    # the four failure classes sum to the misses; with the hits they cover all 30
    assert sum(a["counts"][c] for c in fa.FAILURE_CLASSES) == a["n_failures"]
    assert a["n_failures"] + a["counts"]["none"] == a["total_verdicts"]
    assert sum(a["counts"].values()) == a["total_verdicts"]


def test_the_hit_count_matches_the_benchmark_file():
    data = json.loads((ROOT / "results" / "benchmark.json").read_text(encoding="utf-8"))
    a = fa.analyse(data)
    assert a["counts"]["none"] == data["overall"]["agent"]["protein_hits"]


def test_the_analysis_does_not_change_the_scoring_thresholds():
    data = json.loads((ROOT / "results" / "benchmark.json").read_text(encoding="utf-8"))
    a = fa.analyse(data)
    assert a["thresholds"] == {"recall_min": RECALL_MIN, "max_span_ratio": MAX_SPAN_RATIO}
    assert (RECALL_MIN, MAX_SPAN_RATIO) == (0.5, 2.0)


def test_the_report_shows_at_most_two_examples_per_class():
    data = json.loads((ROOT / "results" / "benchmark.json").read_text(encoding="utf-8"))
    a = fa.analyse(data)
    md = fa.render_markdown(a)
    for cls in fa.CLASSES:
        assert f"### `{cls}` ({a['counts'][cls]})" in md
        rows = fa._example_rows(a["verdicts"], cls)
        assert len(rows) == min(2, a["counts"][cls])


def test_the_committed_report_matches_a_fresh_analysis():
    path = ROOT / "results" / "failure_analysis.json"
    if not path.exists():
        pytest.skip("results/failure_analysis.json not generated yet")
    rec = json.loads(path.read_text(encoding="utf-8"))
    data = json.loads((ROOT / "results" / "benchmark.json").read_text(encoding="utf-8"))
    fresh = fa.analyse(data, rec["arm"])
    for key in ("counts", "verdicts", "total_verdicts", "n_failures", "n_hits", "thresholds"):
        assert fresh[key] == rec[key], key


def test_the_committed_markdown_matches_a_fresh_render():
    """The .md is rendered output too, not just the .json."""
    md_path = ROOT / "results" / "failure_analysis.md"
    json_path = ROOT / "results" / "failure_analysis.json"
    if not (md_path.exists() and json_path.exists()):
        pytest.skip("results/failure_analysis.* not generated yet")
    rec = json.loads(json_path.read_text(encoding="utf-8"))
    fresh = fa.render_markdown(rec).strip().splitlines()
    committed = md_path.read_text(encoding="utf-8").strip().splitlines()

    def drop_timestamp(lines):
        return [x for x in lines if "Generated by" not in x]

    assert drop_timestamp(fresh) == drop_timestamp(committed)


def test_rendering_twice_gives_the_same_markdown():
    data = json.loads((ROOT / "results" / "benchmark.json").read_text(encoding="utf-8"))
    a = fa.analyse(data)
    assert fa.render_markdown(a) == fa.render_markdown(a)
