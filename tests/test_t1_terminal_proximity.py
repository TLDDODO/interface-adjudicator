"""T1 - terminal-proximity trap check.

The check asks whether most of a predicted interface is packed against a chain
terminus, which is a reported prediction failure mode. It must report a caution with a
reason and never reject a prediction outright.
"""
import json
from pathlib import Path

import pytest

from agent.structures import terminal_proximity_check

ROOT = Path(__file__).resolve().parent.parent


def test_mostly_terminal_interface_triggers_a_caution():
    # 8 of 10 residues sit in the last 15 of a 200-residue chain
    residues = [f"A{p}" for p in (190, 191, 192, 193, 194, 195, 196, 197)] + ["A100", "A101"]
    r = terminal_proximity_check(residues, 200)

    assert r["status"] == "caution"
    assert r["n_near_terminus"] == 8 and r["n_interface_residues"] == 10
    assert r["fraction_near_terminus"] == 0.8
    assert r["near_c_terminus"] == [190, 191, 192, 193, 194, 195, 196, 197]
    assert r["near_n_terminus"] == []
    # a caution explains itself and does not overrule the prediction
    assert "C-terminus" in r["reason"]
    assert "not a rejection" in r["reason"]


def test_central_interface_does_not_trigger():
    residues = [f"A{p}" for p in (90, 95, 100, 105, 110, 115, 120, 125, 130, 135)]
    r = terminal_proximity_check(residues, 200)

    assert r["status"] == "ok"
    assert r["n_near_terminus"] == 0
    assert r["fraction_near_terminus"] == 0.0
    assert "below the 50% threshold" in r["reason"]


def test_n_terminal_cluster_also_triggers():
    r = terminal_proximity_check([1, 2, 3, 4, 5, 6, 120], 200)
    assert r["status"] == "caution"
    assert r["near_n_terminus"] == [1, 2, 3, 4, 5, 6] and r["near_c_terminus"] == []
    assert "N-terminus" in r["reason"]


def test_window_is_configurable():
    residues = [f"A{p}" for p in (180, 181, 182, 100)]
    assert terminal_proximity_check(residues, 200, window=15)["status"] == "ok"
    assert terminal_proximity_check(residues, 200, window=25)["status"] == "caution"


def test_window_can_be_set_from_the_environment(monkeypatch):
    monkeypatch.setenv("TERMINAL_WINDOW", "25")
    residues = [f"A{p}" for p in (180, 181, 182, 100)]
    r = terminal_proximity_check(residues, 200)
    assert r["window"] == 25 and r["status"] == "caution"


@pytest.mark.parametrize("residues, length, fragment", [
    ([], 200, "nothing to place"),
    (["A10"], None, "sequence length is unknown"),
    (["A10"], 0, "sequence length is unknown"),
    ([5, 10], 30, "cannot discriminate"),          # 30 <= 2*15: every residue is terminal
    ([500, 600], 200, "outside 1-200"),
])
def test_unanswerable_cases_report_pending_not_a_verdict(residues, length, fragment):
    r = terminal_proximity_check(residues, length)
    assert r["status"] == "pending"
    assert fragment in r["reason"]


def test_out_of_range_residues_are_reported_and_excluded():
    r = terminal_proximity_check([190, 191, 192, 100, 999], 200)
    assert r["out_of_range"] == [999]
    assert r["n_interface_residues"] == 4           # 999 is not counted in the denominator
    assert r["status"] == "caution"


def test_the_check_never_rejects():
    """Whatever the input, the check returns a status but no reject/invalid verdict."""
    for residues, length in (([195, 196, 197], 200), ([100], 200), ([], 200), ([1], None)):
        r = terminal_proximity_check(residues, length)
        assert r["status"] in ("caution", "ok", "pending")
        assert "reject" not in json.dumps(r).lower().replace("not a rejection", "")


def test_fat10_mad2_md_interface_is_flagged_as_terminal():
    """The real committed MD interface against the recorded FAT10 sequence length.

    Sequence length comes from results/error_injection.json, whose control case
    recorded it from a live UniProt call - it is not typed in here.
    """
    occupancy = next(iter(json.loads(
        (ROOT / "analysis" / "md_interface_scores.json").read_text(encoding="utf-8")).values()))
    length = json.loads((ROOT / "results" / "error_injection.json").read_text(
        encoding="utf-8"))["control"]["evidence"]["sequence_length"]

    r = terminal_proximity_check(list(occupancy), length)

    assert r["status"] == "caution"
    assert r["near_n_terminus"] == []               # the MD interface is C-terminal
    assert r["n_near_terminus"] > r["n_interface_residues"] / 2
    assert "C-terminus" in r["reason"]


def test_recorded_result_matches_a_fresh_run():
    """results/terminal_proximity.json is script output, not a hand-written file.

    The recorded inputs are pinned to their sources first, so editing the inputs inside
    the record cannot make the recomputation agree with itself.
    """
    path = ROOT / "results" / "terminal_proximity.json"
    if not path.exists():
        pytest.skip("results/terminal_proximity.json not generated yet")
    rec = json.loads(path.read_text(encoding="utf-8"))

    # inputs must match the committed MD scores and the recorded sequence length
    occupancy = next(iter(json.loads(
        (ROOT / "analysis" / "md_interface_scores.json").read_text(encoding="utf-8")).values()))
    assert rec["interface_residues"] == list(occupancy)
    assert rec["check"]["sequence_length"] == json.loads(
        (ROOT / "results" / "error_injection.json").read_text(
            encoding="utf-8"))["control"]["evidence"]["sequence_length"]

    fresh = terminal_proximity_check(rec["interface_residues"],
                                     rec["check"]["sequence_length"],
                                     window=rec["check"]["window"])
    assert fresh == rec["check"]
