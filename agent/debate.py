"""Multi-agent debate over a REAL conflict: MD interface vs NMR expectation.

This is not theater. There is a genuine disagreement in the evidence:
  - the 100 ns MD (on the AF3 starting model) puts the FAT10-MAD2 interface on
    FAT10's C-terminal region (UBL2 + tail),
  - the literature/NMR says MAD2 binds the N-terminal first ubl domain (UBL1).
Two advocate agents argue each side from the SAME real facts; a judge weighs them.
Every number handed to the agents is real (MD occupancies, UniProt-verified domain
boundaries); the agents may only interpret, not invent.

    export DEEPSEEK_API_KEY=...
    python -m agent.debate
"""
from __future__ import annotations
import json
import re
from pathlib import Path

from .llm_client import make_client, MODEL
from .tools import get_expected_interface_region
from .skills import load_skill
from .runlog import RunRecorder

INTERFACE_CUTOFF = 0.5
DEBATE_GOAL = "convene_debate: advocates for each conflicting evidence source, then judge"

# What each kind of evidence is called when it takes a side. The role is chosen from the
# evidence's own type, so a pair with no MD gets advocates named after what it actually has.
SOURCE_ROLES = {
    "md": ("MD / simulation advocate",
           "contact occupancy from a molecular-dynamics trajectory"),
    "literature": ("Literature advocate", "residue ranges reported in published papers"),
    "nmr": ("NMR / literature advocate", "an NMR or published experimental assignment"),
    "annotation": ("Sequence-annotation advocate",
                   "domain, motif and region boundaries from the UniProt feature table"),
    "partner": ("Partner-interface advocate",
                "the face this protein uses in solved complexes with OTHER partners"),
    "structure": ("Structural advocate", "contacts observed in a solved structure"),
}


def _resnum(label):
    m = re.search(r"(\d+)", label)
    return int(m.group(1)) if m else 0


def domains_for(uniprot: str) -> dict:
    """Domain boundaries for one accession, from UniProt.

    There is no hardcoded table any more: a pair the agent was never built around cannot have
    its domains guessed, and a stale constant silently mislabels every residue. When UniProt
    cannot be reached this reports `pending` with the reason, and the debate runs without the
    domain labels rather than on invented ones.
    """
    from .tools import _uniprot_features
    try:
        got = _uniprot_features(uniprot)
    except Exception as exc:
        return {"status": "pending", "uniprot": uniprot, "real": False,
                "reason": f"UniProt feature table unavailable ({type(exc).__name__}); "
                          f"domain boundaries are not substituted"}
    feats = [f for f in (got.get("features") or [])
             if f.get("start") is not None and f.get("end") is not None]
    if not feats:
        return {"status": "pending", "uniprot": uniprot, "real": False,
                "reason": "UniProt returned no domain/region/motif features for this accession"}
    return {"status": "live", "uniprot": uniprot, "real": True,
            "protein": got.get("name"), "length": got.get("length"),
            "domains": {f"{f.get('description') or f.get('type')} ({f.get('type')})":
                        [f["start"], f["end"]] for f in feats}}


def _domain_of(n: int, domains: dict) -> str:
    for name, (lo, hi) in (domains or {}).items():
        if lo <= n <= hi:
            return name
    return "outside annotated domains"


def evidence_bundle(conflict: dict) -> dict:
    """The facts handed to every agent, built from THIS case's conflicting evidence.

    `conflict` is `{"uniprot": acc, "sides": [side, ...]}` where each side carries its own
    `source_kind`, the residues or range it claims, and where that claim came from. Nothing is
    read from a fixed file: the caller passes what the run actually collected, so a pair with
    no MD debates whichever two sources disagree.
    """
    accession = conflict.get("uniprot")
    domains = domains_for(accession) if accession else {
        "status": "pending", "real": False, "reason": "no accession given"}
    table = domains.get("domains") or {}
    sides = []
    for side in conflict.get("sides") or []:
        kind = side.get("source_kind", "structure")
        role, what = SOURCE_ROLES.get(kind, SOURCE_ROLES["structure"])
        residues = side.get("residues") or []
        sides.append({
            "role": role, "source_kind": kind, "this_evidence_is": what,
            "claimed_residues": residues,
            "claimed_range": side.get("range"),
            "domain_of_each_claimed_residue": {
                r: _domain_of(_resnum(r), table) for r in residues} if table else
                "pending - domain boundaries unavailable",
            "provenance": side.get("provenance"),
            "label": side.get("label"),
        })
    return {
        "uniprot": accession,
        "protein": domains.get("protein"),
        "domains": domains,
        "sides": sides,
        "the_disagreement": conflict.get("summary"),
        "note": "Every number here came from a tool call in this run. Interpret them; do not "
                "invent residues, scores or citations.",
    }


def _ask(client, system, facts, extra="", rec=None):
    msg = client.chat.completions.create(
        model=MODEL, temperature=0,
        messages=[{"role": "system", "content": system},
                  {"role": "user", "content": f"FACTS (JSON):\n{json.dumps(facts, indent=2)}\n{extra}"}])
    if rec is not None:
        rec.llm(msg)
    return msg.choices[0].message.content


# Role prompts are defined in skills/*.md (the real source); inline text is fallback.
ADVOCATE_MD = load_skill("md_advocate",
    "You are the MD advocate. Argue as strongly as you legitimately can that the "
    "C-terminal interface should not be dismissed. Use only the given facts; do not "
    "invent numbers. 4-6 sentences.")

ADVOCATE_NMR = load_skill("nmr_advocate",
    "You are the NMR/literature advocate. Argue why the model's interface is suspect "
    "and where MAD2 is expected to bind (note the AlphaFold Gly-Gly tail-docking "
    "artifact). Use only the given facts. 4-6 sentences.")

JUDGE = load_skill("judge",
    "You are the JUDGE. Separate whether the model CONTRADICTS the literature (factual) "
    "from which side is actually right (unknown — no experimental complex). Do not "
    "declare a winner; recommend an experiment. Respond ONLY as JSON with keys: "
    "interface_shown_by_data, contradicts_literature_expectation, "
    "true_interface_experimentally_known, confidence_in_contradiction, "
    "confidence_in_which_side_is_right, flags, recommendation, reasoning.")


def _extract_json(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return {"error": "no JSON", "raw": (text or "")[:400]}
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError as e:
        return {"error": str(e), "raw": (text or "")[:400]}


def _advocate_prompt(side: dict) -> str:
    """The advocate's brief, named after the evidence it is actually arguing from."""
    skill = {"md": "md_advocate", "nmr": "nmr_advocate"}.get(side["source_kind"])
    if skill:
        loaded = load_skill(skill, "")
        if loaded:
            return loaded
    return (f"You are the {side['role']}. The evidence you argue from is "
            f"{side['this_evidence_is']}. Argue as strongly as you legitimately can that the "
            f"region it supports should not be dismissed, and say plainly what your own "
            f"evidence CANNOT establish. Use only the given facts; do not invent residues, "
            f"scores or citations. 4-6 sentences.")


def run(conflict: dict | None = None):
    """Convene the debate over `conflict`, or over the FAT10-MAD2 case when none is given.

    The roles are not fixed: one advocate per side, named after that side's own evidence
    type, so a pair with no MD run gets advocates for whatever two sources disagree.
    """
    from . import events
    conflict = conflict or fat10_conflict()
    facts = evidence_bundle(conflict)
    sides = facts["sides"]
    if len(sides) < 2:
        # Checked before the client is built: one side is a statement, not a debate, and
        # there is nothing for a judge to weigh.
        return {"status": "pending", "real": False,
                "note": "a debate needs two conflicting sides; "
                        f"{len(sides)} was supplied"}
    client = make_client()
    rec = RunRecorder("debate", MODEL, DEBATE_GOAL)

    arguments = []
    for side in sides:
        print(f"Round 1: {side['role']} ...")
        events.emit("debate_round", round=1, role=side["source_kind"])
        text = _ask(client, _advocate_prompt(side), facts, rec=rec)
        events.emit("debate_round_done", round=1, role=side["source_kind"],
                    excerpt=(text or "")[:400])
        arguments.append((side, text))

    print("Round 2: judge ...")
    events.emit("debate_round", round=2, role="judge")
    heard = "\n\n".join(f"{s['role'].upper()} said:\n{t}" for s, t in arguments)
    verdict = _extract_json(_ask(client, JUDGE, facts, extra=f"\n{heard}", rec=rec))
    events.emit("debate_round_done", round=2, role="judge",
                excerpt=str(verdict.get("reasoning") or "")[:400])
    verdict.setdefault("sides", [s["role"] for s in sides])
    verdict.setdefault("uniprot", facts.get("uniprot"))
    rec.finish(verdict)

    title = facts.get("protein") or facts.get("uniprot") or "interface"
    body = "\n\n".join(f"## {s['role']}\n*arguing from {s['this_evidence_is']}*\n\n{t}"
                        for s, t in arguments)
    domains = facts["domains"]
    domain_line = (f"{len(domains.get('domains') or {})} UniProt features (live)"
                   if domains.get("real") else
                   f"**pending** — {domains.get('reason')}")
    report = f"""# Multi-Agent Debate — {title}

**The conflict (real):** {facts.get('the_disagreement') or 'see the sides below'}

**Facts handed to every agent (all from this run's tool calls):**
- Domain boundaries: {domain_line}
""" + "".join(
        f"- {s['role']}: {s.get('claimed_range') or ', '.join(s['claimed_residues'][:12]) or 'pending'}"
        f"{' — ' + str(s['provenance']) if s.get('provenance') else ''}\n" for s in sides) + f"""
{body}

## Judge's verdict
```json
{json.dumps(verdict, indent=2, ensure_ascii=False)}
```
"""
    out = Path("outputs")
    out.mkdir(exist_ok=True)
    (out / "debate_report.md").write_text(report, encoding="utf-8")
    print("\nWROTE outputs/debate_report.md")
    print(json.dumps(verdict, indent=2, ensure_ascii=False)[:600])
    return verdict


def fat10_conflict() -> dict:
    """The v1 FAT10-MAD2 conflict, expressed in the same shape as any other case's.

    The MD occupancies still come from the committed run; what changed is that they are now
    passed IN as one side of a conflict rather than read inside evidence_bundle(), and the
    domain boundaries come from UniProt instead of a constant.
    """
    data = json.loads(Path("analysis/md_interface_scores.json").read_text())
    method, occ = next(iter(data.items()))
    core = {k: v for k, v in occ.items() if v >= INTERFACE_CUTOFF}
    expected = get_expected_interface_region()
    return {
        "uniprot": "O15205",
        "summary": "The 100 ns MD on the AF3 starting model puts the interface on FAT10's "
                   "C-terminal region; the literature/NMR expects binding via the N-terminal "
                   "UBL1. Neither has an experimental complex to settle it.",
        "sides": [
            {"source_kind": "md", "label": method, "residues": list(core),
             "provenance": "starting complex = AlphaFold3 multimer; 100 ns explicit-solvent "
                           "MD; occupancies " + ", ".join(f"{k} {v:.2f}" for k, v in core.items())},
            {"source_kind": "nmr", "label": expected.get("expected_region"),
             "range": expected.get("residue_range"),
             "provenance": expected.get("source")},
        ],
    }


if __name__ == "__main__":
    run()


# --- finding a real conflict in what the run actually collected ---------------------------
def _merge(ivals):
    out = []
    for lo, hi in sorted(ivals):
        if out and lo <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(out[-1][1], hi))
        else:
            out.append((lo, hi))
    return out


def _span_text(ivals) -> str:
    return ", ".join(f"{lo}-{hi}" for lo, hi in ivals)


# How much of the smaller claim must be shared for two sources to count as agreeing.
# A single residue touching is not agreement: MD occupancy and a partner face are both
# scattered across a protein, so some incidental overlap is near-certain. This is a stated
# convention, not a fitted value - results/debate_wiring.md reports how the trigger count
# changes across 0.25 / 0.5 / 0.75, and the benchmark cases are not close to the boundary.
MIN_OVERLAP = 0.5


def _size(ivals) -> int:
    return sum(hi - lo + 1 for lo, hi in ivals)


def _shared(a, b) -> int:
    return sum(max(0, min(hi_a, hi_b) - max(lo_a, lo_b) + 1)
               for lo_a, hi_a in a for lo_b, hi_b in b)


def agreement(a, b) -> float:
    """Share of the smaller claim that the two claims have in common, 0.0 to 1.0."""
    smaller = min(_size(a), _size(b))
    return _shared(a, b) / smaller if smaller else 0.0


def collect_claims(transcript, accession: str, md_for: str | None = None) -> list[dict]:
    """Every residue-region claim this run collected for one accession, with its source.

    Reads only tool results already in the transcript - no tool is called and no source is
    added. A tool that returned `pending` contributes nothing, so a pair with no MD simply
    has fewer sides.
    """
    claims: list[dict] = []
    for entry in transcript or []:
        for action in (entry.get("actions") or []):
            name, out = action.get("tool"), action.get("result")
            if not isinstance(out, dict) or out.get("status") == "pending":
                continue
            if name == "get_partner_interfaces":
                if out.get("uniprot") != accession:
                    continue
                regions = out.get("recurrent_regions") or []
                ivals = []
                for r in regions:
                    if isinstance(r, (list, tuple)) and len(r) == 2:
                        ivals.append((int(r[0]), int(r[1])))
                    elif isinstance(r, dict) and r.get("start") is not None:
                        ivals.append((int(r["start"]), int(r["end"])))
                if ivals:
                    claims.append({"source_kind": "partner", "intervals": _merge(ivals),
                                   "label": "face reused against other partners",
                                   "provenance": f"PDBe, {out.get('n_partners')} partner "
                                                 f"complex(es); see `partners` for the PDB ids"})
            elif name == "get_expected_interface_region":
                feats = ((out.get("proteins") or {}).get(accession) or {}).get("features") or []
                ivals = [(int(f["start"]), int(f["end"])) for f in feats
                         if f.get("start") is not None and f.get("end") is not None
                         # a region step 1b marked as not supporting an interface is not a claim
                         and "DISORDERED" not in str(f.get("what_this_supports") or "")
                         and "DIFFERENT PARTNER" not in str(f.get("what_this_supports") or "")]
                if ivals:
                    claims.append({"source_kind": "annotation", "intervals": _merge(ivals),
                                   "label": "UniProt domain/motif boundaries",
                                   "provenance": "UniProt feature table (live)"})
            elif name == "get_md_interface_scores":
                # The MD result carries no accession: the scores are for the protein the
                # case's md_scores file is about. Without this, FAT10's occupancies were
                # attributed to MAD2 as well, inventing a claim MAD2 has no evidence for.
                if md_for and accession != md_for:
                    continue
                occ = out.get("persistent_interface_occupancy") or out.get("occupancy") or {}
                nums = [_resnum(k) for k in occ if _resnum(k)]
                if nums:
                    claims.append({"source_kind": "md", "intervals": _merge(
                        [(n, n) for n in nums]), "label": "MD contact occupancy",
                        "provenance": "molecular-dynamics contact occupancy from this run"})
    return claims


def detect_conflict(transcript, accession: str, summary: str | None = None,
                    md_for: str | None = None, min_overlap: float = MIN_OVERLAP) -> dict | None:
    """Two sources pointing at different places, or None.

    Two methods pointing at parts of one region agree about where the interface is. Two whose
    claims barely touch do not, however many residues each lists - and both MD occupancy and a
    partner face are scattered, so requiring strict disjointness would mean no conflict is ever
    found, including the FAT10-MAD2 contradiction this project exists to report.
    """
    claims = collect_claims(transcript, accession, md_for=md_for)
    for i, a in enumerate(claims):
        for b in claims[i + 1:]:
            if a["source_kind"] == b["source_kind"]:
                continue
            shared = agreement(a["intervals"], b["intervals"])
            if shared >= min_overlap:
                continue
            return {
                "agreement": round(shared, 3),
                "uniprot": accession,
                "summary": summary or (
                    f"For {accession}, {a['label']} points at {_span_text(a['intervals'])} "
                    f"while {b['label']} points at {_span_text(b['intervals'])}. Only "
                    f"{shared:.0%} of the smaller claim is shared, so they are not describing "
                    f"the same interface."),
                "sides": [
                    {"source_kind": s["source_kind"], "label": s["label"],
                     "range": _span_text(s["intervals"]),
                     "residues": [str(lo) if lo == hi else f"{lo}-{hi}"
                                  for lo, hi in s["intervals"]],
                     "provenance": s["provenance"]}
                    for s in (a, b)],
            }
    return None
