"""The loop decides its own next action and its own stopping point."""
import json

import pytest

from agent import cases, run_agent, runlog


# --- the evidence state the decision is made from ---------------------------------------------
def _case():
    return cases.default_case()


def _entry(tool, result, args=None):
    return {"step": 0, "reasoning": None, "thought": None,
            "actions": [{"tool": tool, "args": args or {}, "result": result}]}


@pytest.mark.parametrize("tool,result,expected", [
    ("fetch_structures", {"source": "pdbe_mcp_live", "structures": [{"pdb_id": "6GF1"}]}, "live"),
    ("get_partner_interfaces", {"source": "PDBe graph-api interface_residues"}, "live"),
    ("search_literature", {"retrieved_live": True, "abstracts": "x"}, "live"),
    ("search_literature", {"retrieved_live": False, "reason": "PubMed unreachable"}, "pending"),
    ("get_expected_interface_region", {"source": "Domain ranges: UniProt O15205 feature "
                                                 "table (verified)."}, "cited"),
    ("fetch_structures", {"source": "verified_snapshot", "structures": []}, "cited"),
    ("get_partner_interfaces", {"status": "pending", "reason": "no partner complexes"}, "pending"),
    ("map_residues", {"residues": []}, "derived"),
    ("anything", {"error": "boom"}, "pending"),
    ("anything", "not a dict", "pending"),
])
def test_each_result_is_labelled_from_its_own_provenance(tool, result, expected):
    label, why = run_agent._label(tool, result)
    assert label == expected
    assert why, "a label without a reason is not auditable"


def test_the_state_names_what_nothing_supports_yet():
    case = _case()
    state = run_agent.evidence_state([], case)
    assert state["counts"]["live"] == 0
    assert any(case.uniprot_a in m for m in state["missing"])
    assert any(case.uniprot_b in m for m in state["missing"])
    assert any("validate_residues" in m for m in state["missing"])


def test_evidence_for_one_protein_does_not_cover_the_other():
    case = _case()
    transcript = [_entry("get_expected_interface_region",
                         {"source": "UniProt feature table (verified)",
                          "uniprot": case.uniprot_a}, {"uniprot": case.uniprot_a})]
    missing = run_agent.evidence_state(transcript, case)["missing"]
    assert not any(case.uniprot_a in m for m in missing)
    assert any(case.uniprot_b in m for m in missing)


def test_a_pending_result_never_counts_as_support():
    case = _case()
    transcript = [_entry("search_literature",
                         {"retrieved_live": False, "reason": "PubMed unreachable",
                          "uniprot": case.uniprot_a}, {"uniprot": case.uniprot_a})]
    state = run_agent.evidence_state(transcript, case)
    assert state["counts"]["pending"] == 1
    assert any(case.uniprot_a in m for m in state["missing"]), \
        "a pending lookup mentioning the accession must not mark it covered"
    assert any("every tool so far reported pending" in m for m in state["missing"])


# --- the loop ---------------------------------------------------------------------------------
def _answer(text, calls):
    return lambda msgs: (text, calls)


def _spy(seen, steps):
    """One recorder used for every step, so the user messages of each step are captured."""
    def step(msgs):
        seen.append([m for m in msgs if m.get("role") == "user"])
        return steps[len(seen) - 1]
    return [step for _ in steps]


SUBMIT = ("WHY: enough to submit.", [
    ("submit_adjudication", {"consensus_interface": ["C160"], "confidence": 0.3,
                             "flags": [], "reasoning": "x"})])


def test_the_state_is_fed_back_between_steps(fake_llm, monkeypatch):
    seen = []
    fake_llm(_spy(seen, [("WHY: nothing yet, so start with the literature.",
                          [("search_literature", {})]), SUBMIT]))
    run_agent.run("goal", verbose=False, adaptive=True)
    assert len(seen) == 2
    assert len(seen[0]) == 1, "the first step sees only the goal"
    state_msg = seen[1][-1]["content"]
    assert "EVIDENCE STATE" in state_msg
    assert "search_literature ->" in state_msg
    assert "Budget used:" in state_msg
    assert "WHY:" in state_msg


def test_the_scripted_flow_feeds_nothing_back(fake_llm):
    seen = []
    fake_llm(_spy(seen, [("start", [("search_literature", {})]), SUBMIT]))
    run_agent.run("goal", verbose=False, adaptive=False)
    assert [len(s) for s in seen] == [1, 1], "the scripted flow only ever sees the goal"


def test_a_repeat_call_is_blocked_and_not_executed(fake_llm, monkeypatch):
    executed = []
    real = run_agent.DISPATCH["search_literature"]
    monkeypatch.setitem(run_agent.DISPATCH, "search_literature",
                        lambda **kw: (executed.append(kw), real(**kw))[1])
    fake_llm([_answer("WHY: start.", [("search_literature", {})]),
              _answer("WHY: again.", [("search_literature", {})]),
              _answer("WHY: submit.", [("submit_adjudication", {
                  "consensus_interface": ["C160"], "confidence": 0.3, "flags": [],
                  "reasoning": "x"})])])
    _result, transcript = run_agent.run("goal", verbose=False, adaptive=True)
    assert len(executed) == 1, "the identical call ran once"
    rejected = [a for e in transcript for a in e["actions"] if a.get("rejected") == "repeat call"]
    assert len(rejected) == 1


def test_the_scripted_flow_still_allows_repeats(fake_llm, monkeypatch):
    executed = []
    real = run_agent.DISPATCH["search_literature"]
    monkeypatch.setitem(run_agent.DISPATCH, "search_literature",
                        lambda **kw: (executed.append(kw), real(**kw))[1])
    fake_llm([_answer("a", [("search_literature", {})]),
              _answer("b", [("search_literature", {})]),
              _answer("c", [("submit_adjudication", {
                  "consensus_interface": ["C160"], "confidence": 0.3, "flags": [],
                  "reasoning": "x"})])])
    run_agent.run("goal", verbose=False, adaptive=False)
    assert len(executed) == 2, "the guard belongs to the adaptive loop only"


def test_the_budget_not_a_round_count_ends_a_run_that_keeps_going(fake_llm, monkeypatch):
    monkeypatch.setattr(run_agent, "_budget_state", lambda rec, started: {
        "used": {"llm_calls": 99, "wall_clock_s": 1.0, "prompt_tokens": 1},
        "limits": {"llm_calls": 1, "wall_clock_s": 999, "prompt_tokens": 999},
        "over": ["llm_calls"]})
    prompts = []

    def spy(msgs):
        prompts.append(msgs[-1].get("content") if msgs[-1].get("role") == "user" else "")
        if len(prompts) == 1:
            return "WHY: start.", [("search_literature", {})]
        return "WHY: out of budget.", [("submit_adjudication", {
            "consensus_interface": [], "confidence": 0.1, "flags": [], "reasoning": "x"})]

    fake_llm([spy, spy])
    run_agent.run("goal", verbose=False, adaptive=True)
    assert "BUDGET REACHED" in prompts[1]
    assert "mark anything unsupported as pending" in prompts[1]


def test_the_decision_reason_and_the_stop_reason_reach_the_run_log(fake_llm, tmp_path,
                                                                   monkeypatch):
    log = tmp_path / "runs.jsonl"
    token = runlog.LOG_PATH.set(str(log))
    try:
        fake_llm([_answer("WHY: no evidence at all yet, so fetch the literature first.",
                          [("search_literature", {})]),
                  _answer("WHY: the MD scores are the only contact evidence.",
                          [("get_md_interface_scores", {})]),
                  _answer("WHY: nothing further can add support.", [
                      ("submit_adjudication", {"consensus_interface": ["C160"],
                                               "confidence": 0.3, "flags": [],
                                               "reasoning": "x"})])])
        run_agent.run("goal", verbose=False, adaptive=True)
    finally:
        runlog.LOG_PATH.reset(token)
    line = json.loads(log.read_text(encoding="utf-8").strip().splitlines()[-1])
    whys = [d["why"] for d in line["decisions"]]
    assert any("no evidence at all yet" in w for w in whys)
    assert any("only contact evidence" in w for w in whys)
    assert line["decisions"][0]["chose"] == ["search_literature"]
    assert line["decisions"][0]["missing"], "what was missing is recorded beside the choice"
    assert line["stop"]["reason"] == "submitted"
    assert line["stop"]["evidence_counts"]["cited"] >= 1


def test_a_scripted_run_leaves_the_decision_fields_empty(fake_llm, tmp_path):
    log = tmp_path / "runs.jsonl"
    token = runlog.LOG_PATH.set(str(log))
    try:
        fake_llm([_answer("x", [("submit_adjudication", {
            "consensus_interface": ["C160"], "confidence": 0.3, "flags": [],
            "reasoning": "x"})])])
        run_agent.run("goal", verbose=False, adaptive=False)
    finally:
        runlog.LOG_PATH.reset(token)
    line = json.loads(log.read_text(encoding="utf-8").strip().splitlines()[-1])
    # The stop record is kept for both loops so they can be compared; `decisions` is what a
    # scripted run leaves empty, and `stop.loop` names which loop ran.
    assert line["decisions"] == []
    assert line["stop"]["loop"] == "scripted"
    assert line["stop"]["reason"] == "submitted"


def test_the_hard_step_cap_is_still_a_backstop(fake_llm):
    fake_llm([_answer(f"WHY: step {i}.", [("search_literature", {"query": f"q{i}"})])
              for i in range(10)])
    result, transcript = run_agent.run("goal", verbose=False, adaptive=True, max_steps=3)
    assert result is None, "no submission was made"
    assert len(transcript) == 3


def test_the_adaptive_run_is_named_as_such_in_the_log(fake_llm, tmp_path):
    log = tmp_path / "runs.jsonl"
    token = runlog.LOG_PATH.set(str(log))
    try:
        fake_llm([_answer("WHY: submit.", [("submit_adjudication", {
            "consensus_interface": ["C160"], "confidence": 0.3, "flags": [],
            "reasoning": "x"})])])
        run_agent.run("goal", verbose=False, adaptive=True)
    finally:
        runlog.LOG_PATH.reset(token)
    line = json.loads(log.read_text(encoding="utf-8").strip().splitlines()[-1])
    assert line["stop"]["loop"] == "adaptive"


def test_the_benchmark_can_run_the_scripted_arm(monkeypatch):
    """The comparison needs both loops behind the same scoring, so the arm is a benchmark
    arm rather than a second runner."""
    from agent import benchmark
    seen = []
    monkeypatch.setattr(benchmark.run_agent, "run",
                        lambda goal, **kw: (seen.append(kw.get("adaptive")), (None, []))[1])
    case = benchmark.load_cases("benchmark/")[0]
    for arm in ("agent", "agent_scripted"):
        benchmark._one(arm, case, "m", 4, tmp_log := __import__("pathlib").Path("/dev/null"),
                       False)
    assert seen == [True, False]
