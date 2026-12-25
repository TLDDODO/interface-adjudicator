from __future__ import annotations
import json
import os
import re
import urllib.request
from dataclasses import asdict

from pydantic import BaseModel, Field, ValidationError

from . import leakage, metrics, net, partners
from .cases import active_case
from .structures import (FAT10_UNIPROT, NTERM_UBL_RANGE, canonical_map,
                         mcp_structures, offline_structures)


# Tools whose per-residue interface scores the team has NOT produced yet. We do not
# fabricate them — the agent is told they are pending so it cannot pretend a
# multi-tool consensus exists.
PENDING_TOOLS = ["AlphaFold-Multimer", "HADDOCK", "PISA"]


def _predictions() -> dict:
    """REAL per-tool, per-residue interface scores. Defaults to the real MD output;
    set INTERFACE_SCORES to override. Returns {} if none present — NO mock data.
    A case without an MD score file (every benchmark pair) has none."""
    path = os.environ.get("INTERFACE_SCORES", active_case().md_scores)
    if path and os.path.exists(path):
        with open(path) as fh:
            return json.load(fh)
    return {}


def get_md_interface_scores(scores_path: str | None = None) -> dict:
    """Real per-residue MAD2-contact occupancy from the 100 ns MD (0..1 = fraction
    of frames in contact). This is real evidence, not a prediction. A case with no MD
    run reports `pending` — never placeholder numbers."""
    scores_path = scores_path or active_case().md_scores
    if not scores_path:
        return {"status": "pending", "real": False,
                "note": "no MD simulation exists for this protein pair — do not use placeholder numbers"}
    if not os.path.exists(scores_path):
        return {"error": f"no MD scores at {scores_path}"}
    with open(scores_path) as fh:
        data = json.load(fh)
    method, occ = next(iter(data.items()))
    metrics.local("MD result file", len(occ))
    return {"method": method, "occupancy": occ,
            "note": "fraction of MD frames each FAT10 residue contacts MAD2 (real)"}


def search_literature(query: str | None = None) -> dict:
    """Search PubMed for the binding region and return real abstracts for the agent to
    read. FAT10-MAD2: falls back to a cited result if PubMed is unreachable. Benchmark
    pairs: papers reporting an experimental complex of the pair are removed, and there
    is no fallback claim."""
    case = active_case()
    query = query or case.literature_query
    if case.generic:
        try:
            from .literature import search_pubmed
            ids, abstracts = search_pubmed(
                query, exclude_pmids=leakage.co_complex_pmids(case) if case.benchmark else ())
        except net.UpstreamUnavailable as exc:
            return {"retrieved_live": False, **exc.as_pending(
                "PubMed could not be reached; no literature claim is substituted for this pair")}
        except Exception as exc:
            return {"retrieved_live": False, "error": type(exc).__name__}
        return {"retrieved_live": bool(abstracts.strip()), "pmids": ids, "abstracts": abstracts[:4000]}
    try:
        from .literature import search_pubmed
        ids, abstracts = search_pubmed(query)
        if abstracts.strip():
            return {"retrieved_live": True, "pmids": ids, "abstracts": abstracts[:4000]}
    except Exception as exc:
        return {"retrieved_live": False, "error": type(exc).__name__,
                "fallback": "Theng et al. 2014 PNAS: MAD2 binds the N-terminal "
                            "(first) ubiquitin-like domain of FAT10"}
    return {"retrieved_live": False,
            "fallback": "Theng et al. 2014 PNAS: MAD2 binds the N-terminal "
                        "(first) ubiquitin-like domain of FAT10"}


def convene_debate() -> dict:
    """Convene the multi-agent debate (MD advocate vs NMR advocate + judge) over the
    current real evidence, and return the judge's calibrated verdict. Call this when
    the MD interface and the literature/domain expectation conflict."""
    if active_case().generic:
        return {"status": "pending", "real": False,
                "note": "no MD run and no NMR/literature conflict exist for this pair, so there is nothing to debate"}
    from .debate import run as _run_debate
    return _run_debate()


def _uniprot_features(acc: str) -> dict:
    url = f"https://rest.uniprot.org/uniprotkb/{acc}.json"
    try:
        j = json.loads(net.fetch(url, source="UniProt").decode())
    except Exception:
        metrics.call("UniProt", 0, ok=False)
        raise
    feats = [{"type": f["type"], "description": f.get("description"),
              "start": f["location"]["start"]["value"], "end": f["location"]["end"]["value"]}
             for f in j.get("features", [])
             if f["type"] in ("Domain", "Region", "Motif", "Repeat", "Zinc finger")]
    metrics.call("UniProt", len(feats))
    return {"name": j["proteinDescription"].get("recommendedName", {}).get("fullName", {}).get("value"),
            "length": j["sequence"]["length"], "features": feats}


def annotate_features(feats, partner_names=()) -> list[dict]:
    """Say what each UniProt annotation can and cannot support, without changing the data.

    Same features, same ranges, no new source - only an explicit note per entry. Step 1a
    measured why: once the agent stopped merging annotations it kept predicting FROM them,
    segment by segment, and two kinds of annotation are actively misleading for an interface:

      * "Disordered" - a region recorded as having no fixed structure is not evidence of a
        structured binding surface. CCNA2's submissions were its Disordered 26-45 and 55-75
        while the true interface is 173-317.
      * "Interaction with <X>" where X is not this pair's partner - that is a different
        partner's binding site. P12004's only annotation is "Interaction with NUDT15" 7-100,
        and the submitted 41-47 sat inside it.

    A domain or motif is marked for what it is: a region the interface may sit inside.
    """
    partners = {str(n).upper() for n in partner_names if n}
    out = []
    for f in feats or []:
        desc = str(f.get("description") or "")
        low = desc.lower()
        note = None
        if "disorder" in low:
            note = ("DISORDERED: no fixed structure is recorded here. This is not evidence of "
                    "a binding surface and on its own does not support an interface "
                    "prediction.")
        elif low.startswith("interaction with"):
            named = desc[len("interaction with"):].strip().upper()
            if named and not any(p and (p in named or named in p) for p in partners):
                note = (f"A DIFFERENT PARTNER's binding site ({desc[len('interaction with'):].strip()}), "
                        f"not this pair's. Proteins do often reuse a face, so it is a "
                        f"hypothesis to corroborate - never evidence on its own.")
            else:
                note = "Names this pair - corroborate it before relying on it."
        elif f.get("type") in ("Domain", "Motif", "Repeat", "Zinc finger"):
            note = (f"A {str(f.get('type')).lower()} boundary: a region the interface may sit "
                    f"INSIDE. The interface is a subset of it, not the whole of it.")
        out.append({**f, "what_this_supports": note} if note else dict(f))
    return out


def get_expected_interface_region(uniprot: str = "O15205") -> dict:
    """Literature/NMR prior for where MAD2 is expected to bind FAT10. Use this as
    the standard to compare the predicted/MD interface against, and FLAG the model
    if the interface falls outside this region. For a benchmark pair there is no such
    prior: it returns the live UniProt domain/region/motif table of both proteins
    (features only - no comments or cross-references, which can name the complex)."""
    case = active_case()
    if case.generic:
        try:
            names = (case.name_a, case.name_b, case.uniprot_a, case.uniprot_b)
            proteins = {}
            for a in (case.uniprot_a, case.uniprot_b):
                got = _uniprot_features(a)
                proteins[a] = {**got,
                               "features": annotate_features(got.get("features"), names)}
            return {"evidence_type": "UniProt feature table (live) - annotations, NOT a known interface",
                    "how_to_use": "These are sequence annotations, not measured contacts. Each "
                                  "carries `what_this_supports`. An interface is a SUBSET of a "
                                  "domain, typically 10-30 residues; submitting a whole "
                                  "annotated range, or several of them, is not a prediction of "
                                  "the interface.",
                    "proteins": proteins}
        except Exception as exc:
            return {"status": "unavailable", "error": type(exc).__name__,
                    "note": "UniProt feature table could not be fetched; nothing is substituted"}
    return {
        "uniprot": uniprot,
        "expected_region": "Ubiquitin-like 1 (N-terminal domain)",
        "residue_range": list(NTERM_UBL_RANGE),   # UniProt O15205 DOMAIN "Ubiquitin-like 1" (verified)
        "other_domains": {"Ubiquitin-like 2 (C-term)": [90, 163], "C-terminal tail": [164, 165]},
        "evidence_type": "CITED literature fact (not derived by this agent)",
        "source": "Domain ranges: UniProt O15205 feature table (verified). Binding region: "
                  "Theng et al. 2014 PNAS + NMR PDB 2MBE (first FAT10 domain). Use "
                  "search_literature to corroborate the binding-region claim live.",
        "note": "If the interface residues fall outside UBL1 (6-81), the model disagrees "
                "with the literature and must be flagged (e.g. an AF3 model that "
                "docked MAD2 onto FAT10's C-terminal region).",
    }


# --- tool implementations (the agent calls these) ----------------------------
def fetch_structures(uniprot: str) -> dict:
    """PDB structures for a UniProt accession. Tries the live PDBe MCP search server
    first; if it cannot be reached, falls back to the verified snapshot, which exists
    only for FAT10 (O15205). PDBE_SOURCE=snapshot skips the live query (offline runs);
    PDBE_SOURCE=mcp disables the fallback."""
    out = _fetch_structures(uniprot)
    case = active_case()
    return leakage.filter_structures(out, case) if case.benchmark else out


def _fetch_structures(uniprot: str) -> dict:
    source = os.environ.get("PDBE_SOURCE", "auto")
    live_error = None
    if source in ("auto", "mcp"):
        try:
            hits = mcp_structures(uniprot)
            return {"uniprot": uniprot, "source": "pdbe_mcp_live",
                    "structures": [asdict(h) for h in hits]}
        except Exception as exc:
            live_error = f"{type(exc).__name__}: {exc}"[:300]
            if source == "mcp":
                return {"uniprot": uniprot, "source": "pdbe_mcp_live", "structures": [],
                        "error": live_error}
    if uniprot == FAT10_UNIPROT:
        out = {"uniprot": uniprot, "source": "verified_snapshot",
               "structures": [asdict(h) for h in offline_structures()]}
    else:
        out = {"uniprot": uniprot, "source": "unavailable", "structures": [],
               "note": "live PDBe query failed and there is no snapshot for this accession"}
    if live_error:
        out["live_error"] = live_error
    return out


# --- partner interfaces (T6) ---------------------------------------------------------
# Input and output are validated by pydantic. A validation failure returns `pending` with
# the reason: a malformed accession or an unexpected payload shape must never reach the
# agent as if it were evidence, and must never raise out of a tool call either.
_ACCESSION = r"^([OPQ][0-9][A-Z0-9]{3}[0-9]|[A-NR-Z][0-9]([A-Z][A-Z0-9]{2}[0-9]){1,2})$"


class _PartnerQuery(BaseModel):
    uniprot: str = Field(pattern=_ACCESSION)


class _PartnerFace(BaseModel):
    partner_accession: str | None = None
    partner_name: str
    pdb_ids: list[str]
    residues: list[int]
    regions: list[list[int]]
    n_residues: int


class _PartnerInterfaces(BaseModel):
    uniprot: str
    live: bool
    source: str
    evidence_type: str
    sequence_length: int | None = None
    n_partners: int
    partners: list[_PartnerFace]
    recurrent_residues: list[int]
    recurrent_regions: list[list[int]]
    withheld: dict
    note: str


def _pending(uniprot: str, reason: str, **extra) -> dict:
    return {"uniprot": uniprot, "status": "pending", "real": False, "live": False,
            "reason": reason, **extra}


def get_partner_interfaces(uniprot: str) -> dict:
    """Residue faces this protein uses in solved complexes with OTHER partners (PDBe).

    Proteins reuse binding surfaces, so a residue that is in the interface against several
    different partners is interface-prone. For a benchmark pair every complex of the two
    proteins under study is withheld, so this can never hand over the answer.
    """
    try:
        query = _PartnerQuery(uniprot=uniprot.strip().upper())
    except ValidationError:
        return _pending(uniprot, f"{uniprot!r} is not a UniProt accession, so no query was made")
    acc = query.uniprot
    case = active_case()

    try:
        payload = partners.fetch_payload(acc)
    except net.UpstreamUnavailable as exc:
        metrics.call("PDBe", 0, ok=False)
        return _pending(acc, f"PDBe could not be reached after {exc.attempts} attempts; "
                             f"no partner face is substituted", error=exc.last_error)
    except Exception as exc:
        metrics.call("PDBe", 0, ok=False)
        return _pending(acc, f"the PDBe partner-interface query failed: {type(exc).__name__}")

    banned = leakage.co_complex_entries(case) if case.benchmark else set()
    try:
        parsed = partners.parse(payload, acc,
                               exclude_accessions=(case.uniprot_a, case.uniprot_b),
                               banned_pdb_ids=banned)
    except Exception as exc:
        metrics.call("PDBe", 0, ok=False)
        return _pending(acc, f"the PDBe partner-interface payload could not be read: "
                             f"{type(exc).__name__}")

    # Tolerant of a malformed shape: the schema check below is what rejects it, and this
    # counter must not raise before the check gets a chance to run.
    kept = parsed.get("partners") or []
    metrics.call("PDBe", sum(p.get("n_residues", 0) for p in kept if isinstance(p, dict)))
    if not kept:
        withheld = parsed["withheld"]
        if withheld["partners"] or withheld["residues"]:
            reason = (f"every partner face for {acc} came from a complex that is held out for "
                      f"this pair, so nothing can be shown "
                      f"({withheld['partners']} partner(s), {withheld['residues']} residue(s) "
                      f"withheld by the leakage filter)")
        else:
            reason = f"PDBe lists no interface residues for {acc} with any partner"
        return _pending(acc, reason, withheld=withheld)

    out = {
        "uniprot": acc, "live": True,
        "source": "PDBe graph-api interface_residues",
        "evidence_type": "LIVE - interface residues observed in solved complexes with other partners",
        "sequence_length": parsed["sequence_length"],
        "n_partners": parsed["n_partners"], "partners": parsed["partners"],
        "recurrent_residues": parsed["recurrent_residues"],
        "recurrent_regions": parsed["recurrent_regions"],
        "withheld": parsed["withheld"],
        "note": "Each partner row is a face this protein uses against THAT partner, with the PDB "
                "entries showing it. `recurrent_residues` are in the interface against two or more "
                "different partners, which is the stronger signal: proteins reuse binding faces. "
                "This is evidence about where a binding site is likely to be - it is not a "
                "measurement of the pair you were asked about.",
    }
    try:
        out = _PartnerInterfaces(**out).model_dump()
    except ValidationError as exc:
        return _pending(acc, f"the partner-interface result failed its own schema check: "
                             f"{exc.error_count()} problem(s); nothing is shown")
    return leakage.guard(out, case) if case.benchmark else out


def list_interface_tools() -> dict:
    return {"available_real": list(_predictions().keys()),
            "pending_no_data_yet": PENDING_TOOLS,
            "note": "Only methods under 'available_real' have real per-residue scores. "
                    "AFM/HADDOCK/PISA are pending team data; a multi-tool consensus "
                    "cannot be computed until they arrive — do not fabricate them."}


def get_tool_prediction(tool: str) -> dict:
    preds = _predictions()
    if tool in preds:
        return {"tool": tool, "scores": preds[tool], "real": True}
    if tool in PENDING_TOOLS:
        return {"tool": tool, "status": "pending", "real": False,
                "note": "no real data yet — awaiting team output; do not use placeholder numbers"}
    return {"error": f"unknown tool '{tool}'", "available": list(preds)}


def map_residues(residues: list, uniprot: str, domain_lo: int = NTERM_UBL_RANGE[0],
                 domain_hi: int = NTERM_UBL_RANGE[1]) -> dict:
    ms = canonical_map(residues, uniprot=uniprot, domain=(domain_lo, domain_hi))
    return {"mappings": [asdict(m) for m in ms]}


VALIDATED_CAP = 80        # per-residue records returned; mismatches are never dropped


def validate_residues(uniprot: str, residues: list) -> dict:
    """Ground-truth check: fetch the real UniProt sequence and verify each
    predicted residue label (e.g. 'L9') matches the actual amino acid at that
    position. Catches wrong numbering or fabricated residues."""
    url = f"https://rest.uniprot.org/uniprotkb/{uniprot}.fasta"
    try:
        fasta = net.fetch(url, source="UniProt").decode()
    except Exception as exc:
        metrics.call("UniProt", 0, ok=False)
        out = {"error": f"could not fetch UniProt {uniprot}: {type(exc).__name__}",
               "validated": [], "note": "residues are NOT grounded against a real sequence"}
        # HTTPError carries .code; net.UpstreamUnavailable carries the last .status it saw
        status = getattr(exc, "code", None)
        if status is None:
            status = getattr(exc, "status", None)
        if status is not None:
            out["http_status"] = status
        return out
    seq = "".join(l.strip() for l in fasta.splitlines() if l and not l.startswith(">"))
    out = []
    for lab in residues:
        m = re.match(r"([A-Z])(\d+)$", lab)
        if not m:
            out.append({"residue": lab, "valid": False, "reason": "unparseable label"})
            continue
        aa, pos = m.group(1), int(m.group(2))
        actual = seq[pos - 1] if 1 <= pos <= len(seq) else None
        out.append({"residue": lab, "expected": aa, "actual_in_sequence": actual,
                    "valid": actual == aa})
    n_bad = sum(1 for v in out if not v.get("valid"))
    metrics.call("UniProt", len(residues))
    res = {"uniprot": uniprot, "sequence_length": len(seq),
           "n_mismatches": n_bad, "n_checked": len(out), "validated": out}
    if len(out) > VALIDATED_CAP:
        # One run asked this tool to check a whole domain and the per-residue list came back
        # at 12k tokens, three times the next largest of 255 recorded calls and over the
        # budget in config/budgets.yaml. The list is capped rather than the budget raised.
        # Every mismatch is kept whatever the cap: a truncation must never be able to hide a
        # residue that failed its check. Only residues that passed are dropped, and the count
        # of dropped ones is reported, so nothing is silently missing.
        bad = [v for v in out if not v.get("valid")]
        good = [v for v in out if v.get("valid")]
        keep = good[:max(0, VALIDATED_CAP - len(bad))]
        res["validated"] = bad + keep
        res["n_valid_omitted"] = len(good) - len(keep)
        res["note"] = (f"{len(out)} residues checked; every one of the {len(bad)} that failed "
                       f"is listed, plus {len(keep)} of the {len(good)} that passed. "
                       f"{res['n_valid_omitted']} passing residues are not listed "
                       f"individually. n_mismatches counts all {len(out)}.")
    return res


DISPATCH = {
    "fetch_structures": fetch_structures,
    "list_interface_tools": list_interface_tools,
    "get_tool_prediction": get_tool_prediction,
    "map_residues": map_residues,
    "validate_residues": validate_residues,
    "get_expected_interface_region": get_expected_interface_region,
    "get_partner_interfaces": get_partner_interfaces,
    "get_md_interface_scores": get_md_interface_scores,
    "search_literature": search_literature,
    "convene_debate": convene_debate,
}

# --- tool schemas (OpenAI / DeepSeek function-calling format) -----------------
TOOLS = [
    {"type": "function", "function": {
        "name": "fetch_structures",
        "description": "Retrieve PDB structures for a UniProt accession from PDBe, to confirm the system.",
        "parameters": {"type": "object", "properties": {
            "uniprot": {"type": "string", "description": "UniProt accession, e.g. O15205"}},
            "required": ["uniprot"]}}},
    {"type": "function", "function": {
        "name": "list_interface_tools",
        "description": "List the interface-prediction tools whose per-residue predictions are available.",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {
        "name": "get_tool_prediction",
        "description": "Get one tool's per-residue interface propensity scores (0..1) and its known caveat.",
        "parameters": {"type": "object", "properties": {
            "tool": {"type": "string", "description": "Tool name from list_interface_tools"}},
            "required": ["tool"]}}},
    {"type": "function", "function": {
        "name": "get_expected_interface_region",
        "description": "Get the literature/NMR-expected binding region (the standard). Compare the predicted/MD interface against it and FLAG the model if the interface falls outside this region.",
        "parameters": {"type": "object", "properties": {
            "uniprot": {"type": "string"}}, "required": []}}},
    {"type": "function", "function": {
        "name": "get_partner_interfaces",
        "description": "Residue faces this protein uses in SOLVED complexes with OTHER partners (live PDBe), each with the PDB entries showing it. Proteins reuse binding surfaces, so residues that are in the interface against two or more different partners are interface-prone. Use this to narrow down where an interface is likely to sit. Complexes of the two proteins under study are withheld.",
        "parameters": {"type": "object", "properties": {
            "uniprot": {"type": "string", "description": "UniProt accession, e.g. P04637"}},
            "required": ["uniprot"]}}},
    {"type": "function", "function": {
        "name": "get_md_interface_scores",
        "description": "Get the REAL per-residue MAD2-contact occupancy from the 100 ns MD simulation (0..1). This is real interface evidence.",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {
        "name": "search_literature",
        "description": "Search PubMed for the FAT10-MAD2 binding region and read the real abstracts to learn which FAT10 domain binds MAD2.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}}, "required": []}}},
    {"type": "function", "function": {
        "name": "convene_debate",
        "description": "Convene a multi-agent debate (MD advocate vs NMR advocate + judge) over the real evidence and get a calibrated verdict. Use this when the MD interface and the literature/domain expectation conflict.",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {
        "name": "map_residues",
        "description": "Map residue labels (e.g. L9) to canonical UniProt numbering and flag whether each is inside the binding domain range.",
        "parameters": {"type": "object", "properties": {
            "residues": {"type": "array", "items": {"type": "string"}},
            "uniprot": {"type": "string"},
            "domain_lo": {"type": "integer"},
            "domain_hi": {"type": "integer"}},
            "required": ["residues", "uniprot"]}}},
    {"type": "function", "function": {
        "name": "validate_residues",
        "description": "Ground-truth check: verify each predicted residue label against the real UniProt sequence (does position 9 really hold Leu for 'L9'?). Use this to catch fabricated or mis-numbered residues before trusting any prediction.",
        "parameters": {"type": "object", "properties": {
            "uniprot": {"type": "string"},
            "residues": {"type": "array", "items": {"type": "string"}}},
            "required": ["uniprot", "residues"]}}},
    {"type": "function", "function": {
        "name": "submit_adjudication",
        "description": "Submit the final interface adjudication and end the task. Call this once you have reasoned over all tools.",
        "parameters": {"type": "object", "properties": {
            "consensus_interface": {"type": "array", "items": {"type": "string"},
                                    "description": "Residues all tools agree are interface."},
            "disputed": {"type": "array", "items": {"type": "string"},
                         "description": "Residues where tools strongly disagree; flag for MD/experiment."},
            "weak": {"type": "array", "items": {"type": "string"},
                     "description": "Ambiguous residues no tool is decisive about."},
            "confidence": {"type": "number", "description": "0..1; lower it if disputes are unresolved."},
            "flags": {"type": "array", "items": {"type": "string"},
                      "description": "Reliability flags / things needing human or MD confirmation."},
            "reasoning": {"type": "string", "description": "Short justification grounded in the tool outputs."}},
            "required": ["consensus_interface", "disputed", "confidence", "reasoning"]}}},
]


# submit_adjudication for a benchmark pair also carries the predicted interface regions
# (scored by the benchmark). The v1 schema (TOOLS) is left untouched for the v1 case.
_PREDICTED_REGIONS = {
    "type": "array",
    "description": (
        "The predicted INTERFACE for EACH of the two proteins, in UniProt numbering: one entry "
        "per contiguous stretch of residues you conclude make contact. "
        "Give SEVERAL entries for the same protein when its contacts fall in separate "
        "stretches - that is expected and is not penalised for the gaps between them. "
        "Do NOT submit one entry spanning from the first contact to the last with everything "
        "in between, and do NOT submit a whole domain or motif range from the UniProt feature "
        "table: an annotation is a region the interface sits inside, not the interface. "
        "An interface is typically 10-30 residues per protein."),
    "items": {"type": "object", "properties": {
        "uniprot": {"type": "string"}, "start": {"type": "integer"}, "end": {"type": "integer"}},
        "required": ["uniprot", "start", "end"]}}


def _readable_regions(regions, accession: str) -> list[tuple[int, int]]:
    out = []
    for r in regions or []:
        try:
            if r["uniprot"] != accession:
                continue
            lo, hi = int(r["start"]), int(r["end"])
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        if lo >= 1 and hi >= lo:
            out.append((lo, hi))
    return sorted(out)


def check_predicted_regions(regions, case, features_by_accession=None) -> str | None:
    """Why this submission cannot be scored, or None when it can be.

    The benchmark scores the UNION of the submitted ranges, so several ranges per protein cost
    nothing while one enclosing range is charged for every residue it covers. Step 0 measured
    the consequence: 6 of 9 missed verdicts were a UniProt annotation submitted as the
    interface - 4 copied verbatim, 2 as the enclosing span over several motifs - and every
    span_exceeded miss had recall 0.867 or better. So the agent found the interface and then
    widened it at the submission step. This is the guard for that step.

    It never supplies residues and never consults the ground truth: the only outside input is
    the UniProt feature table the agent was already given, and the rule is that an annotation
    is not a measured contact surface. On a complaint the caller asks for a resubmission; if
    the agent submits the same thing again, its answer stands.
    """
    if not isinstance(regions, list) or not regions:
        return ("predicted_regions must be a non-empty ARRAY of "
                '{"uniprot": "<accession>", "start": <int>, "end": <int>} objects, one per '
                "contiguous stretch of interface residues. A dict keyed by accession, or prose "
                "such as \"57-90 (Ras-binding domain)\", cannot be scored.")
    accessions = [a for a in (case.uniprot_a, case.uniprot_b) if a]
    for accession in accessions:
        if not _readable_regions(regions, accession):
            named = [r for r in regions
                     if isinstance(r, dict) and r.get("uniprot") == accession]
            if named:
                return (f"the entry/entries for {accession} could not be read as "
                        f"start/end integers: {named[:2]}. Resubmit {accession} with integer "
                        f"start and end.")
            return (f"no region was submitted for {accession}. Submit one entry per contiguous "
                    f"stretch of interface residues for BOTH proteins.")
    for accession in accessions:
        ivals = _readable_regions(regions, accession)
        feats = (features_by_accession or {}).get(accession) or []
        for lo, hi in ivals:
            for f in feats:
                if (f.get("start"), f.get("end")) == (lo, hi):
                    return (f"{accession} {lo}-{hi} is exactly the UniProt "
                            f"{f.get('type')} \"{f.get('description')}\" annotation. That is a "
                            f"region the interface sits INSIDE, not the interface. Submit the "
                            f"residues within it that your evidence shows make contact.")
            inside = [f for f in feats if f.get("start") is not None and f.get("end") is not None
                      and lo <= f["start"] and f["end"] <= hi]
            if len(inside) >= 2:
                names = ", ".join(f'{f.get("description")} {f["start"]}-{f["end"]}'
                                  for f in sorted(inside, key=lambda f: f["start"]))
                return (f"{accession} {lo}-{hi} is one range covering several separate "
                        f"annotated regions ({names}) and everything between them. Submit each "
                        f"contacting stretch as its own entry instead of one range spanning "
                        f"all of them.")
    return None


def tools_for(case) -> list:
    if not case.generic:
        return TOOLS
    import copy
    tools = copy.deepcopy(TOOLS)
    sub = next(t for t in tools if t["function"]["name"] == "submit_adjudication")
    params = sub["function"]["parameters"]
    params["properties"]["predicted_regions"] = _PREDICTED_REGIONS
    params["required"] = params["required"] + ["predicted_regions"]
    # the 6-81 default is FAT10's UBL1; a benchmark pair has no such default
    mp = next(t for t in tools if t["function"]["name"] == "map_residues")["function"]["parameters"]
    mp["required"] = mp["required"] + ["domain_lo", "domain_hi"]
    return tools
