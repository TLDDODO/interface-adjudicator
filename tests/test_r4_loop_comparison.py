"""The comparison between the two loops, offline."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import run_loop_comparison as cmp  # noqa: E402


def test_a_dry_run_produces_both_arms_and_says_it_is_a_dry_run(tmp_path):
    assert cmp.main(["--dry-run", "--out", str(tmp_path)]) == 0
    data = json.loads((tmp_path / "adaptive_loop.json").read_text(encoding="utf-8"))
    assert set(cmp.ARMS) <= set(data["cases"][0])
    for arm in cmp.ARMS:
        assert data["summary"][arm]["runs"] > 0
    md = (tmp_path / "adaptive_loop.md").read_text(encoding="utf-8")
    assert "**This is a dry run**" in md, "a fake-client score must never read as a result"
    assert "say nothing about quality" in md


def test_the_report_carries_the_noise_caveat_and_what_it_does_not_establish(tmp_path):
    cmp.main(["--dry-run", "--out", str(tmp_path)])
    md = (tmp_path / "adaptive_loop.md").read_text(encoding="utf-8")
    assert "What this does not establish" in md
    assert "run-to-run noise" in md
    assert "compares those three together" in md


def test_every_number_in_the_report_comes_from_the_json(tmp_path):
    cmp.main(["--dry-run", "--out", str(tmp_path)])
    first = (tmp_path / "adaptive_loop.md").read_text(encoding="utf-8")
    data = json.loads((tmp_path / "adaptive_loop.json").read_text(encoding="utf-8"))
    data["summary"]["agent"]["mean_rounds"] = 99.0
    (tmp_path / "adaptive_loop.json").write_text(json.dumps(data), encoding="utf-8")
    cmp.main(["--render-only", "--out", str(tmp_path)])
    second = (tmp_path / "adaptive_loop.md").read_text(encoding="utf-8")
    assert "99.00" in second and "99.00" not in first


def test_a_lower_adaptive_score_is_reported_as_lower(tmp_path):
    cmp.main(["--dry-run", "--out", str(tmp_path)])
    data = json.loads((tmp_path / "adaptive_loop.json").read_text(encoding="utf-8"))
    data["summary"]["agent"]["mean_score"] = 0.4
    data["summary"]["agent_scripted"]["mean_score"] = 0.7
    (tmp_path / "adaptive_loop.json").write_text(json.dumps(data), encoding="utf-8")
    cmp.main(["--render-only", "--out", str(tmp_path)])
    md = (tmp_path / "adaptive_loop.md").read_text(encoding="utf-8")
    assert "0.300 LOWER" in md, "a regression must be stated as one"


def test_an_equal_score_is_not_dressed_up_as_an_improvement(tmp_path):
    cmp.main(["--dry-run", "--out", str(tmp_path)])
    data = json.loads((tmp_path / "adaptive_loop.json").read_text(encoding="utf-8"))
    data["summary"]["agent"]["mean_score"] = 0.6
    data["summary"]["agent_scripted"]["mean_score"] = 0.6
    (tmp_path / "adaptive_loop.json").write_text(json.dumps(data), encoding="utf-8")
    cmp.main(["--render-only", "--out", str(tmp_path)])
    md = (tmp_path / "adaptive_loop.md").read_text(encoding="utf-8")
    assert "scored the same" in md and "did not improve" in md


def test_a_live_run_without_a_key_is_blocked_rather_than_faked(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert cmp.main(["--out", str(tmp_path)]) == 1
    assert not (tmp_path / "adaptive_loop.json").exists()
