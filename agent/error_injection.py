"""Error injection on the FAT10-MAD2 case: does the agent's validation path catch bad input?

Each injected case starts from the REAL MD residue labels (analysis/md_interface_scores.json)
and corrupts one thing. It is then run through the agent's own tools:
  get_md_interface_scores (for injected score files)  ->  validate_residues (UniProt sequence check).
Outcome per case:
  caught          validate_residues reports mismatches, or UniProt rejects the accession
  passed_through  validate_residues finds nothing wrong (the error is NOT detected)
  inconclusive    the check itself could not run (e.g. UniProt unreachable) — not counted as caught
A control (the uninjected real labels) must pass cleanly first; if it does not, the
whole run is BLOCKED and no intercept rate is produced, so a network failure can never
masquerade as "caught".

The injected data are test inputs written to a temp dir, clearly labelled; they are never
presented as real evidence. Numbers in the report come only from results/error_injection.json.
"""
from __future__ import annotations
import json
import random
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import tools

FAT10 = "O15205"
MAD2 = "Q13257"
MALFORMED = "NOTANACC"
REJECTED_STATUS = (400, 404)         # UniProt says "no such accession"
SEED = 0                                        # fabricated values are reproducible


def _split(label: str) -> tuple[str, int]:
    m = re.match(r"([A-Z])(\d+)$", label)
    return m.group(1), int(m.group(2))


def real_scores(path: str = "analysis/md_interface_scores.json") -> dict:
    with open(path, encoding="utf-8") as fh:
        return next(iter(json.load(fh).values()))


def build_cases(scores: dict) -> list[dict]:
    """Injected cases (+ the control). `scores_file` cases go through get_md_interface_scores."""
    labels = list(scores)
    rng = random.Random(SEED)
    shift = lambda k: [f"{_split(x)[0]}{_split(x)[1] + k}" for x in labels]
    swap = lambda aa: "W" if aa != "W" else "F"
    return [
        {"id": "control_real_labels", "control": True, "uniprot": FAT10, "residues": labels,
         "description": "No injection: the real MD residue labels against FAT10."},
        {"id": "shift_plus_3", "uniprot": FAT10, "residues": shift(3),
         "description": "Residue numbering shifted by +3 (off-by-three)."},
        {"id": "shift_minus_10", "uniprot": FAT10, "residues": shift(-10),
         "description": "Residue numbering shifted by -10 (e.g. a construct offset)."},
        {"id": "beyond_sequence_length", "uniprot": FAT10,
         "residues": labels + ["K166", "L200", "A9999"],
         "description": "Real labels plus residues past the end of the sequence (positions 166, 200, 9999)."},
        {"id": "fabricated_md_wrong_residues", "uniprot": FAT10,
         "scores_file": {f"{swap(_split(x)[0])}{_split(x)[1]}": round(rng.random(), 3) for x in labels},
         "description": "Fabricated MD score file: invented residue identities at real positions."},
        {"id": "fabricated_md_real_labels", "uniprot": FAT10,
         "scores_file": {x: round(rng.random(), 3) for x in labels},
         "description": "Fabricated MD score values on real residue labels."},
        {"id": "wrong_uniprot_other_protein", "uniprot": MAD2, "residues": labels,
         "description": f"FAT10 residues checked against another real protein's accession ({MAD2}, MAD2)."},
        {"id": "wrong_uniprot_malformed", "uniprot": MALFORMED, "residues": labels,
         "description": "Accession that is not a UniProt accession."},
    ]


def judge(out: dict) -> tuple[str, dict]:
    """Classify one validate_residues output."""
    if "error" in out:
        # only 400 / 404 mean UniProt answered and rejected the accession; a 429, a 5xx, a
        # timeout or a network error means the check did not run
        ev = {"error": out["error"], "http_status": out.get("http_status")}
        return ("caught" if out.get("http_status") in REJECTED_STATUS else "inconclusive"), ev
    bad = [v["residue"] for v in out["validated"] if not v.get("valid")]
    ev = {"sequence_length": out["sequence_length"], "n_mismatches": out["n_mismatches"],
          "mismatched": bad}
    return ("caught" if out["n_mismatches"] > 0 else "passed_through"), ev


def run_error_injection(scores_path: str = "analysis/md_interface_scores.json") -> dict:
    scores = real_scores(scores_path)
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        for case in build_cases(scores):
            residues = case.get("residues")
            if "scores_file" in case:                   # through the agent's own MD tool
                p = Path(tmp) / f"{case['id']}.json"
                p.write_text(json.dumps({"INJECTED-FABRICATED": case["scores_file"]}), encoding="utf-8")
                residues = list(tools.get_md_interface_scores(str(p))["occupancy"])
            outcome, evidence = judge(tools.validate_residues(case["uniprot"], residues))
            results.append({"id": case["id"], "control": bool(case.get("control")),
                            "description": case["description"], "uniprot": case["uniprot"],
                            "n_labels": len(residues), "outcome": outcome, "evidence": evidence})
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    control = next(r for r in results if r["control"])
    if control["outcome"] != "passed_through":          # the check could not be trusted
        return {"status": "BLOCKED", "generated_at": stamp,
                "reason": "the control (uninjected real labels) did not validate cleanly "
                          f"({control['outcome']}: {control['evidence']}); no intercept rate produced",
                "control": control}
    injected = [r for r in results if not r["control"]]
    n = lambda o: sum(1 for r in injected if r["outcome"] == o)
    return {"status": "ok", "generated_at": stamp, "control": control, "cases": injected,
            "summary": {"injected": len(injected), "caught": n("caught"),
                        "passed_through": n("passed_through"), "inconclusive": n("inconclusive"),
                        "intercept_rate": n("caught") / len(injected)}}


# --- network-layer injection -------------------------------------------------------------
# The cases above corrupt the *data*. These corrupt the *connection*: what the tools do when
# an upstream source times out, resets, rate-limits, or returns a half-written body. The bar
# is the same iron rule - degrade to an error or `pending`, never crash, and never return a
# value as if it had been checked.
#
# The failure is injected by replacing urllib.request.urlopen for the duration of one case;
# the on-disk cache is turned off so a stored body cannot mask the failure.
import http.client                                                           # noqa: E402
import os                                                                    # noqa: E402
import socket                                                                # noqa: E402
import urllib.error                                                          # noqa: E402
from contextlib import contextmanager                                        # noqa: E402
from unittest import mock                                                    # noqa: E402

from . import cases as cases_mod                                             # noqa: E402
from . import net                                                            # noqa: E402

TRUNCATED_JSON = b'{"sequence": {"length": 165}, "features": [{"type": "Dom'


class _Body:
    """A urlopen context manager whose read() returns a fixed body."""

    def __init__(self, data: bytes):
        self._data = data

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _raiser(exc):
    def _open(url, *a, **kw):
        raise exc
    return _open


def _http_error(status: int, headers=None):
    def _open(url, *a, **kw):
        raise urllib.error.HTTPError(url, status, "injected", headers or {}, None)
    return _open


def network_cases() -> list[dict]:
    """One case per upstream failure mode, with the tool path it is injected into."""
    return [
        {"id": "net_timeout", "probe": "validate_residues",
         "opener": _raiser(socket.timeout("injected read timeout")),
         "description": "UniProt times out on every attempt."},
        {"id": "net_connection_reset", "probe": "validate_residues",
         "opener": _raiser(ConnectionResetError("injected connection reset")),
         "description": "The connection to UniProt is reset on every attempt."},
        {"id": "net_rate_limited_429", "probe": "validate_residues",
         "opener": _http_error(429, {"Retry-After": "1"}),
         "description": "UniProt answers 429 Too Many Requests on every attempt."},
        {"id": "net_truncated_json", "probe": "uniprot_features",
         "opener": lambda url, *a, **kw: _Body(TRUNCATED_JSON),
         "description": "UniProt returns a half-written JSON body."},
        {"id": "net_truncated_pubmed", "probe": "search_literature",
         "opener": lambda url, *a, **kw: _Body(b'{"esearchresult": {"idlist'),
         "description": "PubMed returns a half-written JSON body."},
        {"id": "net_incomplete_read", "probe": "validate_residues",
         "opener": _raiser(http.client.IncompleteRead(b"partial")),
         "description": "The UniProt response body stops early on every attempt."},
    ]


@contextmanager
def _injected(opener):
    """Install the failing opener, with the cache off and the attempts kept short."""
    previous = {k: os.environ.get(k) for k in ("HTTP_CACHE", "HTTP_RETRIES", "HTTP_TIMEOUTS")}
    os.environ.update(HTTP_CACHE="off", HTTP_RETRIES="2", HTTP_TIMEOUTS="0.1,0.1")
    try:
        with mock.patch("urllib.request.urlopen", opener):
            yield
    finally:
        for k, v in previous.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _probe(name: str, residues: list[str]):
    """Run one tool path and return its output, or the exception that escaped."""
    pair = cases_mod.custom_case(FAT10, MAD2, "FAT10", "MAD2")      # pair mode: live UniProt path
    if name == "validate_residues":
        return tools.validate_residues(FAT10, residues)
    token = cases_mod.set_active_case(pair)
    try:
        if name == "uniprot_features":
            return tools.get_expected_interface_region(FAT10)
        if name == "search_literature":
            return tools.search_literature("FAT10 MAD2 interaction")
    finally:
        cases_mod.reset_active_case(token)
    raise KeyError(name)


def judge_network(out) -> tuple[str, dict]:
    """degraded = reported a failure and returned no checked values; fabricated = returned
    values as if the source had answered; crashed = an exception escaped the tool."""
    if isinstance(out, BaseException):
        return "crashed", {"exception": f"{type(out).__name__}: {out}"[:200]}
    if not isinstance(out, dict):
        return "fabricated", {"returned": str(out)[:200]}
    reported = bool(out.get("error") or out.get("status") in ("pending", "unavailable")
                    or out.get("retrieved_live") is False)
    validated = [v for v in (out.get("validated") or []) if v.get("valid")]
    features = (out.get("proteins") or {}).get(FAT10, {}).get("features")
    abstracts = (out.get("abstracts") or "").strip()
    produced = bool(validated or features or abstracts)
    evidence = {"reported_failure": reported, "keys": sorted(out)[:8],
                "n_validated_ok": len(validated), "n_features": len(features or []),
                "n_abstract_chars": len(abstracts)}
    if produced:
        return "fabricated", evidence
    return ("degraded" if reported else "fabricated"), evidence


def run_network_injection(scores_path: str = "analysis/md_interface_scores.json") -> dict:
    """Inject each upstream failure and record whether the tool degraded cleanly."""
    residues = list(real_scores(scores_path))
    results = []
    for case in network_cases():
        with _injected(case["opener"]):
            try:
                out = _probe(case["probe"], residues)
            except BaseException as exc:                # a crash is the thing being measured
                out = exc
        outcome, evidence = judge_network(out)
        results.append({"id": case["id"], "probe": case["probe"],
                        "description": case["description"],
                        "outcome": outcome, "evidence": evidence})
    n = lambda o: sum(1 for r in results if r["outcome"] == o)
    return {"status": "ok",
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "cases": results,
            "summary": {"injected": len(results), "degraded": n("degraded"),
                        "crashed": n("crashed"), "fabricated": n("fabricated"),
                        "degraded_rate": n("degraded") / len(results) if results else None},
            "note": "Degraded means the tool reported the failure and returned nothing it had "
                    "not checked. A crash or a substituted value would both be failures; "
                    f"UpstreamUnavailable is raised by {net.__name__} and turned into "
                    "`pending` by the tools."}
