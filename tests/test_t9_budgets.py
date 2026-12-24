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


# --- calibration: the claim that budgets are arithmetic, not intuition ------------------------
def _suggested(out: str) -> dict:
    import re
    found = {}
    for line in out.splitlines():
        m = re.match(r"\s+(\w+):\s+\{max_seconds: ([\d.]+), max_approx_out_tokens: (\d+)\}", line)
        if m:
            found[m.group(1)] = (float(m.group(2)), int(m.group(3)))
    return found


def test_suggest_reproduces_the_documented_arithmetic(budget_file, log):
    """config/budgets.yaml names `--suggest --factor 2.5` as the provenance of its caps, so
    the arithmetic behind that claim has to be pinned."""
    out = _run(budget_file, log, "--suggest", "--factor", "2.5")
    assert out.returncode == 0
    got = _suggested(out.stdout)
    # fetch_structures: observed 3.0 s and 100 approx tokens in the fixture.
    # 3.0 x 2.5 = 7.5 s, but the current budget is 10.0 and --suggest never lowers one.
    # 100 x 2.5 = 250 -> rounded up to the next 100 is 300, below the current 1000, so 1000.
    assert got["fetch_structures"] == (10.0, 1000)
    # map_residues: observed 0.1 s / 20 tokens -> floors apply, current budget 2.0 s / 500.
    assert got["map_residues"] == (2.0, 500)


def test_suggest_scales_with_the_factor(budget_file, log):
    """A larger factor must give more headroom, or the number is not arithmetic on the log."""
    data = yaml.safe_load(budget_file.read_text(encoding="utf-8"))
    data["tools"]["fetch_structures"] = {"max_seconds": 0.1, "max_approx_out_tokens": 1}
    budget_file.write_text(yaml.safe_dump(data), encoding="utf-8")
    low = _suggested(_run(budget_file, log, "--suggest", "--factor", "2").stdout)
    high = _suggested(_run(budget_file, log, "--suggest", "--factor", "10").stdout)
    assert high["fetch_structures"][0] > low["fetch_structures"][0]
    assert high["fetch_structures"][1] > low["fetch_structures"][1]
    # 3.0 s x 2 = 6.0; 100 tok x 2 = 200, which is below the 300 floor, so 300. The budget
    # was lowered to 1 above, so the never-lower guard does not raise either of them.
    assert low["fetch_structures"] == (6.0, 300)


def test_suggest_never_proposes_lowering_a_budget(budget_file, log):
    """A log is a sample; tightening on it would make a budget a tripwire for unseen traffic."""
    data = yaml.safe_load(budget_file.read_text(encoding="utf-8"))
    data["tools"]["fetch_structures"] = {"max_seconds": 999.0, "max_approx_out_tokens": 99999}
    budget_file.write_text(yaml.safe_dump(data), encoding="utf-8")
    got = _suggested(_run(budget_file, log, "--suggest").stdout)
    assert got["fetch_structures"] == (999.0, 99999)


def test_suggest_states_its_rule_and_how_to_regenerate(budget_file, log):
    out = _run(budget_file, log, "--suggest", "--factor", "2.5").stdout
    assert "observed maximum x 2.5" in out
    assert "--suggest --factor 2.5" in out, "the output must say how to reproduce itself"
    assert "recorded calls" in out, "and how much evidence it rests on"


def test_suggest_and_show_observed_write_nothing(budget_file, log, tmp_path):
    """Reporting modes must not quietly rewrite the committed report."""
    target = tmp_path / "budgets.json"
    for mode in ("--suggest", "--show-observed"):
        assert not target.exists()
        assert _run(budget_file, log, mode).returncode == 0
        assert not target.exists(), f"{mode} wrote {target.name}"


def test_show_observed_prints_the_observation_beside_the_budget(budget_file, log):
    out = _run(budget_file, log, "--show-observed")
    assert out.returncode == 0
    row = [l for l in out.stdout.splitlines() if l.startswith("fetch_structures")][0]
    assert "3.0" in row and "10.0" in row            # observed, then its budget
    assert "approximation" in out.stdout             # the caveat travels with the figure


def test_the_reporting_modes_say_so_when_there_is_nothing_to_report(budget_file, tmp_path):
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    for mode, phrase in (("--suggest", "nothing to suggest"),
                         ("--show-observed", "No per-call records")):
        out = _run(budget_file, empty, mode)
        assert out.returncode == 0 and phrase in out.stdout


def test_show_observed_also_prints_the_per_run_maxima(budget_file, log):
    """config/budgets.yaml points at this command for the per-run figures behind its caps, so
    it has to actually print them."""
    out = _run(budget_file, log, "--show-observed")
    assert out.returncode == 0
    assert "per run" in out.stdout
    for metric in ("prompt_tokens", "completion_tokens", "wall_clock_s", "llm_calls"):
        row = [l for l in out.stdout.splitlines() if l.startswith(metric)]
        assert row, f"{metric} is missing from --show-observed"
    prompt_row = [l for l in out.stdout.splitlines() if l.startswith("prompt_tokens")][0]
    assert "1000" in prompt_row and "5000" in prompt_row     # observed, then its budget
    assert "exact" in out.stdout, "the per-run figures must be marked exact, not approximate"


# --- breaches from before the enforcement date -----------------------------------------------
def _run_with_a_breach(stamp: str) -> dict:
    return {"kind": "agent", "case": "x", "timestamp": stamp,
            "tool_calls": [{"tool": "validate_residues", "approx_output_tokens": 99999}]}


def test_a_breach_after_the_enforcement_date_still_fails():
    data = {"enforced_from": "2026-12-24T16:30:00Z",
            "tools": {"validate_residues": {"max_approx_out_tokens": 4000}}}
    report = B.check([_run_with_a_breach("2026-12-25T00:00:00Z")], data)
    assert report["status"] == "over_budget"
    assert len(report["violations"]) == 1 and not report["fixed_breaches"]


def test_a_breach_before_it_is_reported_rather_than_dropped():
    data = {"enforced_from": "2026-12-24T16:30:00Z",
            "tools": {"validate_residues": {"max_approx_out_tokens": 4000}}}
    report = B.check([_run_with_a_breach("2026-12-24T16:14:24Z")], data)
    assert report["status"] == "ok", "an old breach must not fail every later check"
    assert not report["violations"]
    assert len(report["fixed_breaches"]) == 1, "it must still be reported, not dropped"
    assert report["fixed_breaches"][0]["observed"] == 99999


def test_without_an_enforcement_date_every_breach_counts():
    data = {"tools": {"validate_residues": {"max_approx_out_tokens": 4000}}}
    report = B.check([_run_with_a_breach("2020-01-01T00:00:00Z")], data)
    assert report["status"] == "over_budget" and not report["fixed_breaches"]


def test_the_waived_breach_is_printed_even_on_a_pass(tmp_path, capsys):
    sys.path.insert(0, str(ROOT / "scripts"))
    import check_budgets
    runs = tmp_path / "runs.jsonl"
    runs.write_text(json.dumps(_run_with_a_breach("2026-12-24T16:14:24Z")) + "\n",
                    encoding="utf-8")
    cfg = tmp_path / "budgets.yaml"
    cfg.write_text('enforced_from: "2026-12-24T16:30:00Z"\n'
                   "tools:\n  validate_residues: {max_approx_out_tokens: 4000}\n",
                   encoding="utf-8")
    code = check_budgets.main(["--budgets", str(cfg), "--runs", str(runs),
                               "--out", str(tmp_path / "budgets.json")])
    out = capsys.readouterr().out
    assert code == 0 and "within budget" in out
    assert "already fixed" in out and "99999" in out


def test_the_committed_config_documents_every_waiver():
    """A date with no stated reason is a silent waiver."""
    text = (ROOT / "config" / "budgets.yaml").read_text(encoding="utf-8")
    data = B.load()
    if data.get("enforced_from"):
        assert str(data["enforced_from"]) in text
        report = B.check(B.read_runs(), data)
        for v in report["fixed_breaches"]:
            stamp = v["where"].split()[-1]
            assert stamp in text, f"waived breach at {stamp} is not explained in budgets.yaml"


def test_a_violation_without_a_timestamp_is_never_waived():
    """`--strict` violations carry where == "--strict", which sorts below any ISO date. The
    waiver is about dates; it must not swallow anything else."""
    data = {"enforced_from": "2026-12-24T16:30:00Z", "tools": {}}
    runs = [{"kind": "agent", "case": "x", "timestamp": "2026-12-25T00:00:00Z",
             "tool_calls": [{"tool": "a_tool_with_no_budget", "approx_output_tokens": 1}]}]
    report = B.check(runs, data, strict=True)
    assert report["status"] == "over_budget", "an unbudgeted tool was waived by the date rule"
    assert not report["fixed_breaches"]
    assert report["violations"][0]["where"] == "--strict"


def test_a_malformed_timestamp_is_not_treated_as_before_the_line():
    data = {"enforced_from": "2026-12-24T16:30:00Z",
            "tools": {"validate_residues": {"max_approx_out_tokens": 4000}}}
    runs = [{"kind": "agent", "case": "x", "timestamp": "not-a-date",
             "tool_calls": [{"tool": "validate_residues", "approx_output_tokens": 99999}]}]
    report = B.check(runs, data)
    assert report["status"] == "over_budget" and not report["fixed_breaches"]
