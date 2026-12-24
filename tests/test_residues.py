"""Unit tests for validate_residues and map_residues.

validate_residues normally fetches the UniProt FASTA. The offline tests feed it a
SYNTHETIC sequence under a synthetic accession ("SYNTH1") to test the logic only; it
is not a real protein. The real O15205 check is the `live` test at the bottom.
"""
import json

import pytest

from agent import tools

SYNTH_ACC = "SYNTH1"
SYNTH_SEQ = "MACDEFGHIK"          # synthetic test fixture, 10 residues


class _Resp:
    def __init__(self, text):
        self._b = text.encode()

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _serve_synthetic(monkeypatch):
    seen = []

    def fake_urlopen(url, timeout=20):
        seen.append(url)
        return _Resp(f">synthetic|{SYNTH_ACC}|test fixture\n{SYNTH_SEQ}\n")

    monkeypatch.setattr(tools.urllib.request, "urlopen", fake_urlopen)
    return seen


def test_validate_residues_flags_matches_and_mismatches(monkeypatch):
    seen = _serve_synthetic(monkeypatch)
    out = tools.validate_residues(SYNTH_ACC, ["M1", "C3", "A3", "K10", "K11", "9K"])

    assert seen == [f"https://rest.uniprot.org/uniprotkb/{SYNTH_ACC}.fasta"]
    assert out["sequence_length"] == len(SYNTH_SEQ)
    by = {v["residue"]: v for v in out["validated"]}
    assert by["M1"]["valid"] and by["C3"]["valid"] and by["K10"]["valid"]
    assert not by["A3"]["valid"] and by["A3"]["actual_in_sequence"] == "C"
    assert not by["K11"]["valid"] and by["K11"]["actual_in_sequence"] is None
    assert not by["9K"]["valid"] and by["9K"]["reason"] == "unparseable label"
    assert out["n_mismatches"] == 3


def test_validate_residues_reports_ungrounded_when_offline():
    out = tools.validate_residues("O15205", ["I163"])      # network blocked by conftest
    assert "error" in out and out["validated"] == []
    assert "NOT grounded" in out["note"]


def test_map_residues_domain_membership():
    out = tools.map_residues(["K31", "I163", "G164"], "O15205", domain_lo=6, domain_hi=81)
    m = {x["residue_label"]: x for x in out["mappings"]}
    assert m["K31"]["in_nterm_ubl"] is True
    assert m["I163"]["in_nterm_ubl"] is False and m["G164"]["in_nterm_ubl"] is False
    assert (m["K31"]["residue_name"], m["I163"]["residue_name"], m["G164"]["residue_name"]) \
        == ("LYS", "ILE", "GLY")
    assert m["I163"]["canonical_uniprot_position"] == 163
    assert all(x["canonical_uniprot_accession"] == "O15205" for x in out["mappings"])


def test_map_residues_skips_unparseable_labels():
    assert tools.map_residues(["31K", "k31", ""], "O15205")["mappings"] == []


@pytest.mark.live
def test_md_labels_match_real_uniprot_sequence():
    """Live: every residue label in the committed MD scores matches UniProt O15205."""
    with open("analysis/md_interface_scores.json") as fh:
        labels = list(next(iter(json.load(fh).values())))
    out = tools.validate_residues("O15205", labels)
    assert "error" not in out, out
    assert out["n_mismatches"] == 0, [v for v in out["validated"] if not v["valid"]]


# --- the per-residue list cannot grow without bound ------------------------------------------
def _long_sequence(monkeypatch, n=400):
    from agent import tools, net
    seq = "M" + "A" * (n - 1)
    monkeypatch.setattr(net, "fetch", lambda url, source=None: (">x\n" + seq).encode())
    return tools, seq


def test_a_long_residue_list_is_capped_but_counts_stay_exact(monkeypatch):
    tools, _ = _long_sequence(monkeypatch)
    residues = [f"A{i}" for i in range(2, 302)]        # 300 valid residues
    out = tools.validate_residues("P00000", residues)
    assert out["n_checked"] == 300
    assert out["n_mismatches"] == 0
    assert len(out["validated"]) == tools.VALIDATED_CAP
    assert out["n_valid_omitted"] == 300 - tools.VALIDATED_CAP
    assert "are not listed individually" in out["note"]


def test_the_cap_never_drops_a_residue_that_failed_its_check(monkeypatch):
    tools, _ = _long_sequence(monkeypatch)
    # 300 valid plus 10 that do not match the sequence, the mismatches last in the input.
    residues = [f"A{i}" for i in range(2, 302)] + [f"W{i}" for i in range(2, 12)]
    out = tools.validate_residues("P00000", residues)
    assert out["n_mismatches"] == 10
    reported_bad = [v for v in out["validated"] if not v["valid"]]
    assert len(reported_bad) == 10, "a mismatch was dropped by the cap"
    assert {v["residue"] for v in reported_bad} == {f"W{i}" for i in range(2, 12)}


def test_a_short_list_is_returned_whole_and_unchanged(monkeypatch):
    tools, _ = _long_sequence(monkeypatch)
    out = tools.validate_residues("P00000", ["A5", "A6"])
    assert len(out["validated"]) == 2
    assert "n_valid_omitted" not in out and "note" not in out


def test_the_capped_output_stays_within_its_budget(monkeypatch):
    """The cap exists because of a budget breach, so the budget is what it is tested against."""
    import json
    from agent import budgets
    tools, _ = _long_sequence(monkeypatch)
    out = tools.validate_residues("P00000", [f"A{i}" for i in range(2, 402)])
    approx = len(json.dumps(out)) // 4
    limit = budgets.load()["tools"]["validate_residues"]["max_approx_out_tokens"]
    assert approx < limit, f"{approx} approx tokens still exceeds the budget of {limit}"
