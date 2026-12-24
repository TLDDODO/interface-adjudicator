"""T9 - budgets, and the proof that they actually fail a build.

The acceptance criterion is behavioural: lower a budget and the check fails; restore it and
the check passes. That is what `test_lowering_a_budget_fails_the_check_and_restoring_it_passes`
does, by running the same command CI runs.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent import budgets as B  # noqa: E402

SCRIPT = ROOT / "scripts" / "check_budgets.py"


def _run(budgets_path, runs_path, *extra):
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--budgets", str(budgets_path),
         "--runs", str(runs_path), "--out", str(Path(runs_path).parent / "budgets.json"),
         *extra],
        capture_output=True, text=True, cwd=ROOT)


@pytest.fixture
def log(tmp_path):
    """One run with one slow-ish tool call, written in the shape the agent writes."""
    path = tmp_path / "runs.jsonl"
    path.write_text(json.dumps({
        "timestamp": "2026-12-24T00:00:00Z", "kind": "agent", "case": "fat10_mad2",
        "llm_calls": 4, "prompt_tokens": 1000, "completion_tokens": 100, "wall_clock_s": 12.0,
        "tools": ["fetch_structures", "map_residues"],
        "tool_calls": [
            {"tool": "fetch_structures", "seconds": 3.0, "output_chars": 400,
             "approx_output_tokens": 100},
            {"tool": "map_residues", "seconds": 0.1, "output_chars": 80,
             "approx_output_tokens": 20}],
    }) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def budget_file(tmp_path):
    path = tmp_path / "budgets.yaml"
    path.write_text(yaml.safe_dump({
        "version": 1,
        "defaults": {"max_seconds": 30.0, "max_approx_out_tokens": 4000},
        "tools": {"fetch_structures": {"max_seconds": 10.0, "max_approx_out_tokens": 1000},
                  "map_residues": {"max_seconds": 2.0, "max_approx_out_tokens": 500}},
        "run": {"max_prompt_tokens": 5000, "max_completion_tokens": 1000,
                "max_wall_clock_s": 60.0, "max_llm_calls": 10},
    }), encoding="utf-8")
    return path


# --- the acceptance criterion -------------------------------------------------------------
def test_lowering_a_budget_fails_the_check_and_restoring_it_passes(budget_file, log):
    """Exactly what the step asks for, run through the same command CI runs."""
    assert _run(budget_file, log).returncode == 0, "the fixture should start within budget"

    original = budget_file.read_text(encoding="utf-8")
    data = yaml.safe_load(original)
    data["tools"]["fetch_structures"]["max_seconds"] = 1.0        # observed 3.0 s
    budget_file.write_text(yaml.safe_dump(data), encoding="utf-8")

    failed = _run(budget_file, log)
    assert failed.returncode == 1
    assert "OVER BUDGET" in failed.stdout
    assert "fetch_structures" in failed.stdout and "3" in failed.stdout

    budget_file.write_text(original, encoding="utf-8")
    assert _run(budget_file, log).returncode == 0


def test_the_committed_budgets_pass_against_the_committed_log():
    """What CI will do on this commit."""
    done = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True,
                          cwd=ROOT)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "within budget" in done.stdout


def test_ci_runs_the_budget_check():
    workflow = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    assert "scripts/check_budgets.py" in workflow


# --- what counts as a violation -------------------------------------------------------------
def test_a_token_budget_is_enforced_as_well_as_a_latency_one(budget_file, log):
    data = yaml.safe_load(budget_file.read_text(encoding="utf-8"))
    data["tools"]["fetch_structures"]["max_approx_out_tokens"] = 10     # observed 100
    budget_file.write_text(yaml.safe_dump(data), encoding="utf-8")
    out = _run(budget_file, log)
    assert out.returncode == 1 and "approx_output_tokens" in out.stdout


@pytest.mark.parametrize("key,metric", [("max_prompt_tokens", "prompt_tokens"),
                                        ("max_completion_tokens", "completion_tokens"),
                                        ("max_wall_clock_s", "wall_clock_s"),
                                        ("max_llm_calls", "llm_calls")])
def test_each_per_run_budget_is_enforced(budget_file, log, key, metric):
    data = yaml.safe_load(budget_file.read_text(encoding="utf-8"))
    data["run"][key] = 0.5
    budget_file.write_text(yaml.safe_dump(data), encoding="utf-8")
    out = _run(budget_file, log)
    assert out.returncode == 1 and metric in out.stdout


def test_a_budget_exactly_met_is_not_a_violation(budget_file, log):
    data = yaml.safe_load(budget_file.read_text(encoding="utf-8"))
    data["tools"]["fetch_structures"]["max_seconds"] = 3.0      # observed exactly 3.0
    budget_file.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert _run(budget_file, log).returncode == 0


def test_a_tool_with_no_entry_falls_back_to_the_defaults(budget_file, log):
    data = yaml.safe_load(budget_file.read_text(encoding="utf-8"))
    del data["tools"]["fetch_structures"]
    data["defaults"]["max_seconds"] = 1.0
    budget_file.write_text(yaml.safe_dump(data), encoding="utf-8")
    out = _run(budget_file, log)
    assert out.returncode == 1, "the default budget must apply to an unlisted tool"


def test_strict_mode_fails_on_a_tool_that_has_no_budget(budget_file, log):
    data = yaml.safe_load(budget_file.read_text(encoding="utf-8"))
    del data["tools"]["fetch_structures"]
    budget_file.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert _run(budget_file, log).returncode == 0                   # defaults cover it
    strict = _run(budget_file, log, "--strict")
    assert strict.returncode == 1 and "no budget entry" in strict.stdout


# --- what it must NOT do ------------------------------------------------------------------------
def test_calls_without_timing_are_skipped_not_guessed_at(budget_file, tmp_path):
    """Lines written before per-call timing existed carry no seconds; inventing one would be
    worse than not checking it."""
    path = tmp_path / "old.jsonl"
    path.write_text(json.dumps({
        "timestamp": "2026-09-01T00:00:00Z", "kind": "agent", "prompt_tokens": 10,
        "tools": ["fetch_structures"]}) + "\n", encoding="utf-8")
    out = _run(budget_file, path)
    assert out.returncode == 0
    report = json.loads((tmp_path / "budgets.json").read_text(encoding="utf-8"))
    assert report["tool_calls_checked"] == 0 and report["runs_checked"] == 1


def test_a_truncated_log_line_is_skipped_rather_than_crashing(budget_file, tmp_path, log):
    text = log.read_text(encoding="utf-8")
    path = tmp_path / "broken.jsonl"
    path.write_text(text + '{"timestamp": "2026-12-24T00', encoding="utf-8")
    out = _run(budget_file, path)
    assert out.returncode == 0 and "1 run(s)" in out.stdout


def test_a_missing_log_is_not_a_pass_by_accident(budget_file, tmp_path):
    out = _run(budget_file, tmp_path / "nothing.jsonl")
    assert out.returncode == 0
    report = json.loads((tmp_path / "budgets.json").read_text(encoding="utf-8"))
    assert report["runs_checked"] == 0
    assert "not checked" in report["note"], "a green check must say what it did not cover"


def test_the_report_says_what_a_pass_does_not_cover(budget_file, log):
    _run(budget_file, log)
    report = json.loads((log.parent / "budgets.json").read_text(encoding="utf-8"))
    assert "Runs that were never logged are not checked" in report["note"]


# --- the recording itself -----------------------------------------------------------------------
def test_the_run_log_records_each_tool_call_with_its_time_and_size():
    from agent import runlog
    rec = runlog.RunRecorder("agent", "m", "goal")
    rec.tool("fetch_structures", seconds=1.25, result={"entries": ["1ABC"]})
    line = rec.record(None)
    assert line["tools"] == ["fetch_structures"]          # the old field keeps its shape
    call = line["tool_calls"][0]
    assert call["tool"] == "fetch_structures" and call["seconds"] == 1.25
    assert call["output_chars"] == len('{"entries": ["1ABC"]}')
    assert call["approx_output_tokens"] == -(-call["output_chars"] // runlog.CHARS_PER_TOKEN)


def test_an_untimed_call_records_no_time_rather_than_zero():
    from agent import runlog
    rec = runlog.RunRecorder("agent", "m", "goal")
    rec.tool("x")
    assert rec.record(None)["tool_calls"] == [{"tool": "x"}]


def test_a_result_that_cannot_be_serialised_still_records_a_size():
    from agent import runlog
    rec = runlog.RunRecorder("agent", "m", "goal")
    rec.tool("x", seconds=0.1, result=object())
    assert rec.record(None)["tool_calls"][0]["output_chars"] > 0


def test_the_approximation_is_labelled_wherever_it_is_used():
    """A character count converted by a fixed rule must never read as a measured tokenization."""
    for path in (ROOT / "config" / "budgets.yaml", ROOT / "agent" / "budgets.py",
                 ROOT / "scripts" / "check_budgets.py"):
        text = path.read_text(encoding="utf-8").lower()
        assert "approxim" in text, path.name
    assert "approx_output_tokens" in (ROOT / "agent" / "runlog.py").read_text(encoding="utf-8")
