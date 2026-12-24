"""T6 - partner interfaces: the face a protein uses with OTHER partners, with the pair's
own complexes held out.
"""
import json

import pytest

from agent import cases, leakage, net, partners, tools

PAIR = ("Q00987", "P04637")          # MDM2 / p53; ground truth 1YCR


def _payload(accession="P04637", data=None, length=393):
    return {accession: {"length": length, "dataType": "INTERACTION INTERFACES",
                        "data": data if data is not None else []}}


def _residue(start, end, pdb_ids):
    return {"startIndex": start, "endIndex": end, "startCode": "GLU", "endCode": "GLU",
            "indexType": "UNIPROT",
            "interactingPDBEntries": [{"pdbId": p, "entityId": 1} for p in pdb_ids],
            "allPDBEntries": list(pdb_ids)}


def _partner(accession, name, residues):
    return {"name": name, "accession": accession, "residues": residues}


# --- parsing ------------------------------------------------------------------------------
def test_contiguous_positions_become_ranges():
    assert partners.as_ranges([3, 4, 5, 9, 10, 20]) == [[3, 5], [9, 10], [20, 20]]
    assert partners.as_ranges([]) == []
    assert partners.as_ranges([7, 7, 7]) == [[7, 7]]


def test_a_partner_face_is_read_with_its_pdb_provenance():
    payload = _payload(data=[_partner("Q09472", "p300", [_residue(17, 19, ["2k8f"])])])
    out = partners.parse(payload, "P04637")
    assert out["n_partners"] == 1
    face = out["partners"][0]
    assert face["residues"] == [17, 18, 19] and face["regions"] == [[17, 19]]
    assert face["pdb_ids"] == ["2k8f"] and face["partner_accession"] == "Q09472"
    assert out["sequence_length"] == 393


def test_residues_seen_against_two_partners_are_recurrent():
    payload = _payload(data=[
        _partner("Q09472", "p300", [_residue(20, 22, ["2k8f"])]),
        _partner("P12345", "other", [_residue(21, 23, ["3abc"])]),
    ])
    out = partners.parse(payload, "P04637")
    assert out["recurrent_residues"] == [21, 22]
    assert out["recurrent_regions"] == [[21, 22]]


def test_a_malformed_residue_row_is_skipped_not_guessed():
    payload = _payload(data=[_partner("Q1", "x", [
        {"startIndex": None, "endIndex": 5, "allPDBEntries": ["1abc"]},
        {"startIndex": 9, "endIndex": 3, "allPDBEntries": ["1abc"]},      # end before start
        _residue(30, 30, ["1abc"]),
    ])])
    out = partners.parse(payload, "P04637")
    assert out["partners"][0]["residues"] == [30]


def test_an_empty_or_unknown_payload_yields_no_partners():
    assert partners.parse({}, "P04637")["n_partners"] == 0
    assert partners.parse(_payload(), "P04637")["n_partners"] == 0
    assert partners.parse(_payload(accession="OTHER"), "P04637")["n_partners"] == 0


# --- leakage ------------------------------------------------------------------------------
def test_the_partner_that_is_the_pair_under_study_is_dropped_whole():
    payload = _payload(data=[
        _partner("Q00987", "MDM2", [_residue(17, 29, ["1ycr"])]),         # the held-out pair
        _partner("Q09472", "p300", [_residue(40, 45, ["2k8f"])]),
    ])
    out = partners.parse(payload, "P04637", exclude_accessions=PAIR, banned_pdb_ids={"1ycr"})
    assert [p["partner_accession"] for p in out["partners"]] == ["Q09472"]
    assert out["withheld"]["partners"] == 1


def test_a_residue_whose_only_evidence_is_a_held_out_entry_is_dropped():
    payload = _payload(data=[_partner("Q09472", "p300", [
        _residue(17, 17, ["1ycr"]),                      # only the held-out complex shows it
        _residue(40, 40, ["1ycr", "2k8f"]),              # also shown elsewhere -> kept
    ])])
    out = partners.parse(payload, "P04637", banned_pdb_ids={"1ycr"})
    face = out["partners"][0]
    assert face["residues"] == [40]
    assert face["pdb_ids"] == ["2k8f"]                   # the held-out id is not reported
    assert out["withheld"]["residues"] == 1


def test_the_withheld_record_never_names_an_accession_or_a_pdb_id():
    """Saying WHAT was withheld would tell the agent the held-out complex exists."""
    payload = _payload(data=[_partner("Q00987", "MDM2", [_residue(17, 29, ["1ycr"])])])
    out = partners.parse(payload, "P04637", exclude_accessions=PAIR, banned_pdb_ids={"1ycr"})
    blob = json.dumps(out["withheld"]).lower()
    assert "q00987" not in blob and "1ycr" not in blob
    assert out["withheld"] == {"partners": 1, "residues": 0}


def test_entry_ids_are_matched_whatever_their_case():
    payload = _payload(data=[_partner("Q1", "x", [_residue(5, 5, ["1YCR"])])])
    out = partners.parse(payload, "P04637", banned_pdb_ids={"1ycr"})
    assert out["n_partners"] == 0 and out["withheld"]["residues"] == 1


@pytest.mark.parametrize("case_id", [c.id for c in cases.load_benchmark()])
def test_no_benchmark_pairs_ground_truth_pdb_can_come_back_from_this_tool(case_id, monkeypatch):
    """The tool is asked for a protein whose payload is stuffed with the held-out complex."""
    case = cases.find_case(case_id)
    truth = case.ground_truth["pdb"]
    payload = _payload(accession=case.uniprot_a, data=[
        _partner(case.uniprot_b, "the held-out partner", [_residue(10, 20, [truth])]),
        _partner("Q09472", "another partner", [_residue(60, 65, [truth])]),
        _partner("P99999", "a third partner", [_residue(80, 85, [truth, "9xyz"])]),
    ])
    monkeypatch.setattr(partners, "fetch_payload", lambda acc: payload)
    monkeypatch.setattr(leakage, "co_complex_entries", lambda c: {truth.upper()})

    token = cases.set_active_case(case)
    try:
        out = tools.get_partner_interfaces(case.uniprot_a)
    finally:
        cases.reset_active_case(token)

    blob = json.dumps(out).lower()
    assert truth.lower() not in blob
    assert case.uniprot_b.lower() not in blob
    # only the residue with independent evidence survives
    assert out.get("status") != "pending"
    assert [p["residues"] for p in out["partners"]] == [[80, 81, 82, 83, 84, 85]]
    assert out["partners"][0]["pdb_ids"] == ["9xyz"]


def test_when_the_filter_empties_the_result_it_says_so_instead_of_reporting_nothing(monkeypatch):
    case = cases.find_case("mdm2_p53")
    payload = _payload(accession="P04637",
                       data=[_partner("Q00987", "MDM2", [_residue(17, 29, ["1ycr"])])])
    monkeypatch.setattr(partners, "fetch_payload", lambda acc: payload)
    monkeypatch.setattr(leakage, "co_complex_entries", lambda c: {"1YCR"})
    token = cases.set_active_case(case)
    try:
        out = tools.get_partner_interfaces("P04637")
    finally:
        cases.reset_active_case(token)
    assert out["status"] == "pending" and out["real"] is False
    assert "held out" in out["reason"] and "leakage filter" in out["reason"]
    assert "1ycr" not in json.dumps(out).lower()


# --- the tool's contract --------------------------------------------------------------------
def test_the_tool_is_offered_to_the_agent_and_dispatchable():
    names = [t["function"]["name"] for t in tools.TOOLS]
    assert "get_partner_interfaces" in names
    assert tools.DISPATCH["get_partner_interfaces"] is tools.get_partner_interfaces
    schema = next(t for t in tools.TOOLS if t["function"]["name"] == "get_partner_interfaces")
    assert schema["function"]["parameters"]["required"] == ["uniprot"]


@pytest.mark.parametrize("bad", ["", "   ", "NOTANACC", "P0", "12345", "O15205;DROP"])
def test_a_malformed_accession_is_pending_and_makes_no_request(bad, monkeypatch):
    monkeypatch.setattr(partners, "fetch_payload",
                        lambda acc: pytest.fail("no request should have been made"))
    out = tools.get_partner_interfaces(bad)
    assert out["status"] == "pending" and out["live"] is False
    assert "not a UniProt accession" in out["reason"]


def test_an_unreachable_pdbe_degrades_to_pending(monkeypatch):
    def boom(acc):
        raise net.UpstreamUnavailable("PDBe", "https://example/x", 3, "timed out")
    monkeypatch.setattr(partners, "fetch_payload", boom)
    out = tools.get_partner_interfaces("P04637")
    assert out["status"] == "pending" and out["real"] is False
    assert "3 attempts" in out["reason"] and out["live"] is False


def test_an_unreadable_payload_is_pending_rather_than_an_exception(monkeypatch):
    monkeypatch.setattr(partners, "fetch_payload", lambda acc: ["not", "a", "mapping"])
    out = tools.get_partner_interfaces("P04637")
    assert out["status"] == "pending"
    assert "could not be read" in out["reason"]


def test_a_result_that_fails_its_own_schema_is_pending_not_returned(monkeypatch):
    """Pydantic validates the output too; a broken shape must not reach the agent."""
    monkeypatch.setattr(partners, "parse", lambda *a, **k: {
        "sequence_length": 10, "partners": [{"partner_name": "x"}],      # missing fields
        "n_partners": 1, "recurrent_residues": [], "recurrent_regions": [],
        "withheld": {"partners": 0, "residues": 0}})
    monkeypatch.setattr(partners, "fetch_payload", lambda acc: _payload())
    out = tools.get_partner_interfaces("P04637")
    assert out["status"] == "pending" and "schema check" in out["reason"]


def test_no_interface_data_at_all_is_pending_with_that_reason(monkeypatch):
    monkeypatch.setattr(partners, "fetch_payload", lambda acc: _payload())
    out = tools.get_partner_interfaces("P04637")
    assert out["status"] == "pending"
    assert "lists no interface residues" in out["reason"]


def test_a_successful_result_is_labelled_live_and_carries_pdb_provenance(monkeypatch):
    payload = _payload(data=[_partner("Q09472", "p300", [_residue(17, 19, ["2k8f", "2mzd"])])])
    monkeypatch.setattr(partners, "fetch_payload", lambda acc: payload)
    out = tools.get_partner_interfaces("p04637")                 # lower case accepted
    assert out["uniprot"] == "P04637" and out["live"] is True
    assert out["source"] == "PDBe graph-api interface_residues"
    assert out["evidence_type"].startswith("LIVE")
    assert out["partners"][0]["pdb_ids"] == ["2k8f", "2mzd"]
    assert "not a measurement of the pair you were asked about" in out["note"]


def test_the_pair_investigator_prompt_points_at_this_tool_first():
    text = (tools.Path("skills/pair_investigator.md").read_text(encoding="utf-8")
            if hasattr(tools, "Path") else
            __import__("pathlib").Path("skills/pair_investigator.md").read_text(encoding="utf-8"))
    body = text.split("===PROMPT===", 1)[1]
    assert "get_partner_interfaces" in body
    assert body.index("get_partner_interfaces") < body.index("get_expected_interface_region")


# --- a malformed tool call must not end the run -------------------------------------------
def test_a_tool_called_with_the_wrong_arguments_does_not_end_the_run(fake_llm, monkeypatch):
    """A live run died with `validate_residues() missing 2 required positional arguments`.
    The model must get that error back as a tool result and be able to carry on."""
    from agent import run_agent

    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key-not-real")
    seen = {}

    def bad_call(msgs):
        return "I will check the residues", [("validate_residues", {})]      # no arguments

    def submit(msgs):
        seen["tool_message"] = [m for m in msgs if m.get("role") == "tool"][-1]["content"]
        return "done", [("submit_adjudication", {
            "consensus_interface": [], "disputed": [], "confidence": 0.1,
            "flags": ["a tool call failed"], "reasoning": "r"})]

    fake_llm([bad_call, submit])
    result, transcript = run_agent.run("test goal", max_steps=4)

    assert result, "the run must finish rather than raise"
    payload = json.loads(seen["tool_message"])
    assert "bad arguments for validate_residues" in payload["error"]
    assert payload["arguments_received"] == {}
    first = transcript[0]["actions"][0]
    assert first["tool"] == "validate_residues" and "error" in first["result"]


def test_a_tool_that_raises_is_reported_rather_than_propagated(fake_llm, monkeypatch):
    from agent import run_agent

    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key-not-real")
    monkeypatch.setitem(run_agent.DISPATCH, "fetch_structures",
                        lambda **kw: (_ for _ in ()).throw(RuntimeError("upstream exploded")))

    def boom(msgs):
        return "fetching", [("fetch_structures", {"uniprot": "O15205"})]

    def submit(msgs):
        return "done", [("submit_adjudication", {
            "consensus_interface": [], "disputed": [], "confidence": 0.1,
            "flags": ["a tool call failed"], "reasoning": "r"})]

    fake_llm([boom, submit])
    result, transcript = run_agent.run("test goal", max_steps=4)
    assert result
    assert transcript[0]["actions"][0]["result"]["error"] == (
        "fetch_structures failed: RuntimeError: upstream exploded")


# --- the filter's default is "withhold" ---------------------------------------------------
def test_a_partner_row_without_an_accession_is_dropped():
    """It cannot be checked against the pair under study, so it is not shown."""
    payload = _payload(data=[
        {"name": "an unidentified binding entity", "residues": [_residue(10, 12, ["1abc"])]},
        _partner("Q09472", "p300", [_residue(40, 42, ["2k8f"])]),
    ])
    out = partners.parse(payload, "P04637", exclude_accessions=PAIR)
    assert [p["partner_accession"] for p in out["partners"]] == ["Q09472"]
    assert out["withheld"]["partners"] == 1


def test_a_residue_with_no_pdb_entry_behind_it_is_withheld():
    """No entry listed means no provenance; reporting it as live evidence with an empty
    pdb_ids list would be worse than withholding it."""
    payload = _payload(data=[_partner("Q09472", "p300", [
        {"startIndex": 5, "endIndex": 5, "interactingPDBEntries": [], "allPDBEntries": []},
        _residue(40, 40, ["2k8f"]),
    ])])
    out = partners.parse(payload, "P04637")
    assert out["partners"][0]["residues"] == [40]
    assert out["withheld"]["residues"] == 1


def test_every_reported_partner_row_carries_at_least_one_pdb_id():
    payload = _payload(data=[
        _partner("Q1", "no provenance", [{"startIndex": 1, "endIndex": 1}]),
        _partner("Q2", "with provenance", [_residue(9, 9, ["1abc"])]),
    ])
    out = partners.parse(payload, "P04637")
    assert all(p["pdb_ids"] for p in out["partners"])
    assert [p["partner_accession"] for p in out["partners"]] == ["Q2"]
