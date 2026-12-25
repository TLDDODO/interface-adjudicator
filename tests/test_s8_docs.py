"""S8: README v2 and business case are generated from results/*.json (no hand-typed numbers)."""
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import generate_docs as gd  # noqa: E402


def _read(p):
    return gd._read(p)


def _sandbox(tmp_path, mutate=None):
    gd.copy_inputs_to(tmp_path)          # every file the generator reads or writes
    data = json.loads((ROOT / "results" / "benchmark.json").read_text(encoding="utf-8"))
    if mutate:
        mutate(data)
    (tmp_path / "results" / "benchmark.json").write_text(json.dumps(data), encoding="utf-8")
    return data


def _write_all(root):
    for rel, text in gd.render_all(root).items():
        with (root / rel).open("w", encoding="utf-8", newline="") as fh:
            fh.write(text)


def test_committed_files_are_up_to_date():
    assert gd.main(["--check"]) == 0


def test_generating_twice_gives_no_diff(tmp_path):
    _sandbox(tmp_path)
    _write_all(tmp_path)
    rels = sorted({rel for rel, _, _ in gd.BLOCKS})
    first = {r: _read(tmp_path / r) for r in rels}
    _write_all(tmp_path)
    assert {r: _read(tmp_path / r) for r in rels} == first
    # the sandbox result equals the committed files (which were produced the same way)
    assert first == {r: _read(ROOT / r) for r in rels}


def test_line_endings_are_preserved(tmp_path):
    _sandbox(tmp_path)
    before = (tmp_path / "README.md").read_bytes().count(b"\r\n")
    _write_all(tmp_path)
    assert (tmp_path / "README.md").read_bytes().count(b"\r\n") >= before


def test_numbers_come_only_from_the_json(tmp_path):
    def mutate(d):
        d["overall"]["agent"]["mean_score"] = 0.777
        d["overall"]["baseline"]["mean_score"] = 0.123
        d["cases"][0]["agent"]["mean_score"] = 0.611
        for r in d["cases"][0]["agent"]["runs"]:
            r["cost_usd"] = 1.0
    _sandbox(tmp_path, mutate)
    _write_all(tmp_path)
    results, biz = _read(tmp_path / "docs" / "results.md"), _read(tmp_path / "docs" / "business_case.md")
    assert "**0.78**" in results and "**0.12**" in results and "| 0.61 |" in results
    assert "agent 0.78" in biz and "0.12" in biz
    assert "0.43" not in results and "0.43" not in biz       # the old value is gone


def test_business_case_states_manual_time_is_unmeasured():
    # C3 replaced the `TBD — manual baseline` row with automated metrics; manual time is still not estimated
    biz = _read(ROOT / "docs" / "business_case.md")
    assert "TBD" not in biz and "Manual time was not measured" in biz and "estimates neither manual time nor manual cost" in biz


@pytest.mark.parametrize("state", ["dry_run", "blocked", "missing"])
def test_no_numbers_from_dry_run_blocked_or_missing_results(tmp_path, state):
    def mutate(d):
        if state == "dry_run":
            d["dry_run"] = True
        elif state == "blocked":
            d.clear()
            d.update({"status": "BLOCKED", "reason": "no key"})
    _sandbox(tmp_path, mutate)
    # Every block whose numbers come from a result file must fall silent when that file is
    # unavailable, so each state is applied to the side files as well - not only to
    # benchmark.json. A block fed by its own file (RAGFINDINGS reads rag_metrics.json) would
    # otherwise keep printing real numbers while the rest of the document says "no results".
    for side in (tmp_path / "results").glob("*.json"):
        if side.name == "benchmark.json":
            continue
        if state == "missing":
            side.unlink()
        else:
            side.write_text(json.dumps({"status": "BLOCKED", "reason": "no key"}),
                            encoding="utf-8")
    if state == "missing":
        (tmp_path / "results" / "benchmark.json").unlink()
    _write_all(tmp_path)
    for rel, name in (("docs/results.md", "BENCHMARK"), ("docs/results.md", "KEYRESULTS"),
                      ("docs/results.md", "TRUTHROBUSTNESS"), ("README.md", "HEADLINE"),
                      ("docs/business_case.md", "BUSINESS"),
                      ("docs/rag_pipeline.md", "RAGFINDINGS")):
        block = re.search(rf"GENERATED:{name}:START -->\r?\n(.*?)\r?\n<!-- GENERATED:{name}:END",
                          _read(tmp_path / rel), re.S).group(1)
        assert not re.search(r"\d\.\d|\$\d|%", block), (rel, block)


def test_hand_written_text_has_no_metrics():
    for rel in ("README.md", "docs/business_case.md"):
        text = re.sub(r"<!-- GENERATED:(\w+):START -->.*?<!-- GENERATED:\1:END -->", "",
                      _read(ROOT / rel), flags=re.S)
        assert not re.search(r"\d\s*%", text), rel
        assert not re.search(r"\d+\.\d+", re.sub(r"\d+\.\d+\.\d+", "", text)) or rel == "README.md", rel
        assert not re.search(r"\$\s*\d", text), rel
    readme = _read(ROOT / "README.md")
    # the only hand-written decimals in the README are pre-existing v1 facts, none are benchmark scores
    results = json.loads((ROOT / "results" / "benchmark.json").read_text(encoding="utf-8"))
    scores = {f"{results['overall'][a]['mean_score']:.2f}" for a in ("agent", "baseline")}
    outside = re.sub(r"<!-- GENERATED:(\w+):START -->.*?<!-- GENERATED:\1:END -->", "", readme, flags=re.S)
    assert not any(s in outside for s in scores)


def test_each_generated_marker_appears_exactly_once():
    for rel, name, _ in gd.BLOCKS:
        text = _read(ROOT / rel)
        assert text.count(f"GENERATED:{name}:START") == 1 and text.count(f"GENERATED:{name}:END") == 1


def test_readme_status_matches_the_recorded_live_checks():
    status = (ROOT / "docs" / "status.md").read_text(encoding="utf-8")
    history = (ROOT / "docs" / "history.md").read_text(encoding="utf-8")
    progress = (ROOT / "docs" / "progress.md").read_text(encoding="utf-8")
    assert "2026-09-26" in status and "PASSED 2/2" in progress          # the live checks it cites happened
    assert "v1 → v2" in history and "Honest status" in status
    assert "not walked through on a real Dify" in status                 # unverified things stay marked


def test_files_named_in_the_readme_exist():
    readme = _read(ROOT / "README.md")
    for rel in re.findall(r"`((?:docs|scripts|results|benchmark|cases|agent)/[\w./-]+\.(?:md|py|json|yaml|jsonl))`", readme):
        assert (ROOT / rel).exists(), rel


# --- the self-consistency row (T10): a measurement whose code was deleted ---------------------
def test_the_consistency_row_is_rendered_from_the_json(tmp_path):
    gd.copy_inputs_to(tmp_path)
    (tmp_path / "results" / "consistency.json").write_text(json.dumps({
        "status": "ok", "dry_run": False, "n": 5,
        "overall": {"n1_mean_score": 0.4, "nN_mean_score": 0.9,
                    "n1_total_cost_usd": 0.01, "nN_total_cost_usd": 0.05}}), encoding="utf-8")
    block = gd.key_results_block.__wrapped__ if hasattr(gd.key_results_block, "__wrapped__") \
        else gd.key_results_block
    gd._DATA_ROOT = tmp_path
    try:
        row = [l for l in block(gd._load(tmp_path)).splitlines() if "Self-consistency" in l]
    finally:
        gd._DATA_ROOT = gd.ROOT
    assert row, "the consistency row is missing"
    assert "0.900 vs 0.400" in row[0] and "5.0x the cost" in row[0]


@pytest.mark.parametrize("state", ["dry_run", "missing"])
def test_a_dry_run_or_missing_consistency_file_renders_no_row(tmp_path, state):
    """A dry run uses a fake client; reporting its scores as a measurement would be a lie."""
    gd.copy_inputs_to(tmp_path)
    target = tmp_path / "results" / "consistency.json"
    if state == "missing":
        target.unlink()
    else:
        target.write_text(json.dumps({
            "status": "ok", "dry_run": True, "n": 5,
            "overall": {"n1_mean_score": 1.0, "nN_mean_score": 1.0,
                        "n1_total_cost_usd": 0.01, "nN_total_cost_usd": 0.05}}), encoding="utf-8")
    gd._DATA_ROOT = tmp_path
    try:
        out = gd.key_results_block(gd._load(tmp_path))
    finally:
        gd._DATA_ROOT = gd.ROOT
    assert "Self-consistency" not in out
