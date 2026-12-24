"""T2 - ipTM triage.

A case may carry the AlphaFold ipTM of its model. The band decides how much
corroboration to demand; it is never a verdict about the interface. Thresholds are the
community convention, not this project's invention (see agent/cases.py, README).
"""
import pytest
import yaml

from agent import cases
from agent.cases import IPTM_CAUTION, IPTM_WORKING, Case, custom_case, iptm_triage, load_case


def test_high_iptm_is_a_working_model():
    t = iptm_triage(0.91)
    assert t["band"] == "working_model" and t["iptm"] == 0.91
    assert "working model" in t["action"]
    assert "no experimental weight" in t["action"]      # still not evidence on its own


def test_middling_iptm_is_a_caution_that_demands_the_full_cross_check():
    t = iptm_triage(0.72)
    assert t["band"] == "caution"
    for expected in ("literature", "partner interfaces", "terminal-proximity", "residue validation"):
        assert expected in t["action"]


def test_low_iptm_is_unresolved_and_is_not_used_as_evidence():
    t = iptm_triage(0.41)
    assert t["band"] == "unresolved"
    assert "do not use the predicted interface as evidence" in t["action"].lower()
    assert "what would settle it" in t["action"]


@pytest.mark.parametrize("value, band", [
    (1.0, "working_model"),
    (IPTM_WORKING, "working_model"),                    # the cut-off itself is usable
    (IPTM_WORKING - 0.01, "caution"),
    (IPTM_CAUTION, "caution"),
    (IPTM_CAUTION - 0.01, "unresolved"),
    (0.0, "unresolved"),
])
def test_band_boundaries(value, band):
    assert iptm_triage(value)["band"] == band


def test_every_band_reports_the_thresholds_and_their_origin():
    for value in (0.9, 0.7, 0.3, None):
        t = iptm_triage(value)
        assert set(t["thresholds"]) == {"working_model", "caution", "unresolved"}
        assert "not established or validated by this repository" in t["basis"]


def test_no_iptm_keeps_the_existing_flow():
    t = iptm_triage(None)
    assert t["band"] == "unscored" and t["iptm"] is None
    assert "existing full evidence flow runs unchanged" in t["action"]
    # the v1 case carries no ipTM, so v1 behaviour is untouched
    assert cases.default_case().iptm is None
    assert cases.default_case().triage()["band"] == "unscored"


@pytest.mark.parametrize("bad", ["high", "", [], {}, 1.5, -0.1, 42, True, False, None.__class__])
def test_a_malformed_iptm_is_rejected_loudly(bad):
    with pytest.raises(ValueError):
        iptm_triage(bad)


def test_a_boolean_is_not_silently_a_perfect_iptm():
    """float(True) is 1.0, which would read as the top band. It must be rejected."""
    with pytest.raises(ValueError):
        iptm_triage(True)


def test_a_numeric_string_is_accepted_so_form_input_need_not_be_converted():
    assert iptm_triage("0.72")["band"] == "caution"
    assert load_case.__module__                      # keep the import used


def test_a_case_file_can_carry_an_iptm(tmp_path):
    spec = {"id": "t2_pair", "name_a": "A", "uniprot_a": "P12345", "name_b": "B",
            "uniprot_b": "Q67890", "goal": "g", "literature_query": "q", "iptm": 0.74}
    path = tmp_path / "t2_pair.yaml"
    path.write_text(yaml.safe_dump(spec), encoding="utf-8")

    case = load_case(path)
    assert case.iptm == 0.74
    assert case.triage()["band"] == "caution"


def test_a_case_file_with_a_bad_iptm_fails_to_load(tmp_path):
    spec = {"id": "t2_bad", "name_a": "A", "uniprot_a": "P12345", "name_b": "B",
            "uniprot_b": "Q67890", "goal": "g", "literature_query": "q", "iptm": 7}
    path = tmp_path / "t2_bad.yaml"
    path.write_text(yaml.safe_dump(spec), encoding="utf-8")
    with pytest.raises(ValueError):
        load_case(path)


def test_a_user_typed_pair_can_supply_an_iptm():
    case = custom_case("P04637", "Q00987", "p53", "MDM2", iptm=0.55)
    assert case.iptm == 0.55 and case.triage()["band"] == "unresolved"
    with pytest.raises(ValueError):
        custom_case("P04637", "Q00987", iptm=2.0)


def test_triage_is_available_on_every_case_including_the_benchmark_pairs():
    for case in cases.load_benchmark():
        assert case.triage()["band"] == "unscored"      # no AF models for the benchmark pairs


def test_a_case_without_the_field_defaults_to_none():
    case = Case(id="x", name_a="A", uniprot_a="P1", name_b="B", uniprot_b="P2",
                goal="g", literature_query="q")
    assert case.iptm is None and case.triage()["band"] == "unscored"
