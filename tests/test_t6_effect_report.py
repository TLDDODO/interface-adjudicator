"""The T6 before/after table in docs/results.md is generated from the committed run files."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import t6_effect  # noqa: E402


def test_every_run_file_is_a_real_benchmark_result():
    for path in sorted(t6_effect.RUNS_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["status"] == "ok" and data["dry_run"] is False
        assert data["runs_per_case"] == 3 and len(data["cases"]) == 5
        assert data["scoring"] == {"recall_min": 0.5, "max_span_ratio": 2.0}


def test_the_committed_json_matches_a_fresh_analysis():
    fresh = t6_effect.analyse()
    committed = json.loads(t6_effect.OUT.read_text(encoding="utf-8"))
    assert committed == fresh


def test_the_reported_numbers_are_read_from_the_run_files():
    data = t6_effect.analyse()
    for row in data["runs"]:
        src = json.loads((t6_effect.RUNS_DIR / f"{row['run']}.json").read_text(encoding="utf-8"))
        assert row["agent"]["mean_score"] == src["overall"]["agent"]["mean_score"]
        assert row["baseline"]["mean_score"] == src["overall"]["baseline"]["mean_score"]
        assert row["agent"]["protein_hits"] == src["overall"]["agent"]["protein_hits"]
    first, last = data["runs"][0], data["runs"][-1]
    assert data["agent_score_change"] == pytest.approx(
        last["agent"]["mean_score"] - first["agent"]["mean_score"], abs=1e-4)


def test_the_readme_block_names_both_changes_and_the_baseline_drift():
    body = t6_effect.render(t6_effect.analyse())
    assert "run-to-run variance" in body
    assert "both are reported rather than one credited" in body
    assert "run_agent.py" in body                      # the second change is named
    assert "results/t6_runs/" in body                  # the numbers are checkable


def test_rendering_twice_gives_the_same_text():
    data = t6_effect.analyse()
    assert t6_effect.render(data) == t6_effect.render(data)


def test_a_missing_run_directory_is_reported_not_guessed(monkeypatch, tmp_path):
    monkeypatch.setattr(t6_effect, "RUNS_DIR", tmp_path)
    data = t6_effect.analyse()
    assert data["status"] == "BLOCKED"
    assert "_No comparison available" in t6_effect.render(data)
