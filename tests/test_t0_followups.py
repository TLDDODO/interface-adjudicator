"""T0 follow-ups: the paraphrase length cap, the baseline-snapshot helpers, and the
generated sentence that states the agent-vs-baseline outcome.

These pin behaviour that was previously only exercised indirectly through whatever
happened to be in the committed run log.
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import baseline_snapshot as bs  # noqa: E402
import generate_docs as gd  # noqa: E402

from api import webview  # noqa: E402

# a long note with no digits and no acronyms, so only the length rule can reject it
LONG_NOTE = ("the predicted interface region for this protein was compared against the "
             "annotation table and against the contact evidence available for the pair, and "
             "the comparison did not settle which placement should be preferred, so the "
             "region is reported together with the comparison rather than as a conclusion "
             "about where the two proteins actually touch each other in a living cell, and "
             "a reader who needs to act on it should treat the region as a starting point "
             "for an experiment rather than as a settled description of the interface")


def test_the_long_note_is_long_enough_to_matter():
    assert len(LONG_NOTE) > 400


def test_a_faithful_paraphrase_of_an_over_long_note_is_accepted():
    """A note near or past 400 characters must still be paraphrasable; otherwise the
    reader always gets the generic fallback for the most detailed note."""
    item = {"zh": f"提醒:{LONG_NOTE}", "en": f"Note: {LONG_NOTE}"}
    assert webview.paraphrase_ok(LONG_NOTE, item)


def test_a_rambling_paraphrase_is_still_rejected():
    padded = LONG_NOTE + " " + "and so on and so forth " * 10
    item = {"zh": f"提醒:{padded}", "en": f"Note: {padded}"}
    assert len(item["en"]) > len(LONG_NOTE) + 40
    assert not webview.paraphrase_ok(LONG_NOTE, item)


def test_a_short_note_keeps_the_four_hundred_character_cap():
    short = "the literature check returned nothing for this pair"
    padded = "Note: " + short + " " + "x" * 400
    assert not webview.paraphrase_ok(short, {"zh": f"提醒:{short}", "en": padded})


def test_the_cap_does_not_loosen_the_other_rules():
    """Length is the only thing that changed: numbers and identifiers still must match."""
    raw = LONG_NOTE + " PISA scored 7 contacts"
    assert webview.paraphrase_ok(raw, {"zh": f"提醒:{raw}", "en": f"Note: {raw}"})
    dropped = raw.replace("7", "9")
    assert not webview.paraphrase_ok(raw, {"zh": f"提醒:{dropped}", "en": f"Note: {dropped}"})
    no_ident = raw.replace("PISA", "the tool")
    assert not webview.paraphrase_ok(raw, {"zh": f"提醒:{no_ident}", "en": f"Note: {no_ident}"})


# --- baseline snapshot helpers --------------------------------------------------------
def _bench(arm, entries):
    """entries: [(case_id, accession, hit, predicted_length, true_span)]"""
    cases = {}
    for cid, acc, hit, plen, span in entries:
        case = cases.setdefault(cid, {"id": cid, arm: {"runs": [{"per_protein": {}}]}})
        case[arm]["runs"][0]["per_protein"][acc] = {
            "hit": hit, "predicted_length": plen, "true_span": span}
    return {"cases": list(cases.values())}


def test_wide_hits_counts_only_hits_at_or_above_the_width():
    data = _bench("baseline", [
        ("c1", "P1", True, 200, 100),      # wide hit
        ("c1", "P2", True, 20, 18),        # narrow hit
        ("c2", "P3", False, 300, 100),     # wide, but not a hit
    ])
    wide, total, examples = bs.wide_hits(data, "baseline", 150)
    assert (wide, total) == (1, 2)         # 2 hits, 1 of them wide
    assert examples == [("c1", "P1", 200, 100)]


def test_wide_hits_is_empty_for_an_arm_with_no_runs():
    assert bs.wide_hits({"cases": []}, "agent", 150) == (0, 0, [])


@pytest.mark.parametrize("value, expected", [
    (None, "n/a"), (0.5, "0.500"), (14, "14"),
])
def test_fmt_renders_missing_values_as_not_available(value, expected):
    assert bs.fmt(value) == expected


def test_git_json_returns_none_for_a_path_that_is_not_there():
    assert bs.git_json("HEAD", "no/such/file.json") is None


# --- the generated comparison sentence --------------------------------------------------
def _data(agent_score, baseline_score):
    return {"overall": {"agent": {"mean_score": agent_score},
                        "baseline": {"mean_score": baseline_score}},
            "scoring": {"max_span_ratio": 2.0}}


def test_the_sentence_says_plainly_when_the_baseline_wins():
    s = gd._comparison_sentence(_data(0.467, 0.700))
    assert "baseline currently scores higher than the agent" in s
    assert "0.233" in s
    assert "do not pay for themselves" in s
    assert "baseline_snapshot.md" in s


def test_the_sentence_says_plainly_when_the_agent_wins():
    s = gd._comparison_sentence(_data(0.70, 0.30))
    assert "agent scores +0.400 above the no-tool baseline" in s


def test_the_sentence_handles_a_tie_and_a_missing_score():
    assert "score the same" in gd._comparison_sentence(_data(0.5, 0.5))
    assert "cannot be compared" in gd._comparison_sentence(_data(None, 0.5))


def test_the_sentence_always_carries_the_span_guard_caveat():
    for a, b in ((0.1, 0.9), (0.9, 0.1), (0.5, 0.5)):
        s = gd._comparison_sentence(_data(a, b))
        assert "span" in s and "near-whole-chain guess passes" in s


def test_the_readme_key_results_use_this_runs_latency_not_the_whole_log():
    """The caption says "N pairs, M runs each", so the latency row must describe that run."""
    data = json.loads((ROOT / "results" / "benchmark.json").read_text(encoding="utf-8"))
    if data.get("status") != "ok" or data.get("dry_run"):
        pytest.skip("no live benchmark results")
    block = gd.key_results_block(data)
    assert f"{data['overall']['agent']['median_latency_s']:.1f} s" in block
    wl = ((data.get("workload") or {}).get("groups") or {}).get("benchmark_agent")
    if wl and abs(wl["median_wall_clock_s"] - data["overall"]["agent"]["median_latency_s"]) > 0.05:
        assert f"{wl['median_wall_clock_s']:.1f} s" not in block
