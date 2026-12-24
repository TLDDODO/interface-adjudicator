#!/usr/bin/env python3
"""Build a single styled HTML report of the whole pipeline — NO Jupyter, NO kernel,
NO sqlite (sidesteps the broken conda). Pure Python.

    export DEEPSEEK_API_KEY=...        # optional: enables literature + debate sections
    python -m analysis.build_report
    # -> outputs/report.html  (open in any browser)
"""
from __future__ import annotations
import html
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from agent.tools import fetch_structures, get_expected_interface_region, get_md_interface_scores

HAVE_KEY = bool(os.environ.get("DEEPSEEK_API_KEY"))
DOMAINS = [("UBL1 (N-term)", 6, 81), ("linker", 82, 89),
           ("UBL2 (C-term)", 90, 163), ("C-term tail", 164, 165)]


def esc(x): return html.escape(str(x))
def rn(l): m = re.search(r"(\d+)", l); return int(m.group(1)) if m else 0
def dom(n):
    for nm, lo, hi in DOMAINS:
        if lo <= n <= hi:
            return nm
    return "outside"


def table(headers, rows):
    h = "".join(f"<th>{esc(c)}</th>" for c in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><thead><tr>{h}</tr></thead><tbody>{body}</tbody></table>"


def stage(num, title, body):
    return f'<section><h2><span class="num">{num}</span>{esc(title)}</h2>{body}</section>'


def build():
    parts = []

    # Stage 1 — literature
    if HAVE_KEY:
        try:
            from agent.literature import retrieve_binding_region
            lit = retrieve_binding_region()
        except Exception as e:
            lit = {"claim": "(literature stage failed)", "source": str(e), "retrieved_live": False}
    else:
        lit = {"retrieved_live": False,
               "claim": "MAD2 binds the N-terminal (first) ubiquitin-like domain of FAT10",
               "source": "Theng et al. 2014 (set DEEPSEEK_API_KEY for live PubMed search)"}
    tag = "🔎 live PubMed" if lit.get("retrieved_live") else "📌 cited"
    parts.append(stage(1, "Literature — where is MAD2 expected to bind?",
                       f'<p class="tag">{tag}</p><p><b>{esc(lit.get("claim","?"))}</b></p>'
                       f'<p class="src">Source: {esc(lit.get("source","?"))}</p>'))

    # Stage 2 — structures + domains
    st = fetch_structures("O15205")["structures"]
    rows = [[esc(s["pdb_id"].upper()), esc(s.get("resolution", "-")),
             esc(s.get("experimental_method", "-"))] for s in st]
    exp = get_expected_interface_region("O15205")
    parts.append(stage(2, "Grounding — real structures + UniProt domains",
                       table(["PDB", "Resolution", "Method"], rows) +
                       f'<p>UniProt-verified domains — <b>UBL1 (expected MAD2 site): {exp["residue_range"]}</b>; '
                       f'others: {esc(exp.get("other_domains"))}</p>'
                       f'<p class="src">{esc(exp.get("evidence_type",""))} — {esc(exp.get("source",""))}</p>'))

    # Stage 3 — MD evidence
    md = get_md_interface_scores()
    occ = md["occupancy"]
    rows = [[esc(k), f"{v:.2f}", esc(dom(rn(k)))]
            for k, v in sorted(occ.items(), key=lambda kv: -kv[1])]
    parts.append(stage(3, f"Real MD evidence — {esc(md['method'])}",
                       table(["Residue", "Occupancy", "Domain"], rows)))

    # Stage 4 — deterministic adjudication
    core = {k: v for k, v in occ.items() if v >= 0.5}
    in_ubl1 = [k for k in core if 6 <= rn(k) <= 81]
    flag = bool(core) and not in_ubl1
    verdict_html = (
        f'<div class="flag">🚩 FLAG — the persistent interface '
        f'({esc(", ".join(core))}) is ENTIRELY OUTSIDE the expected UBL1 (6–81). '
        f'Model contradicts the literature.</div>'
        if flag else
        f'<div class="ok">✅ interface overlaps UBL1: {esc(", ".join(in_ubl1))}</div>')
    parts.append(stage(4, "Adjudication — MD interface vs expected domain",
                       f'<p>Persistent interface (occ ≥ 0.5): <b>{esc(", ".join(core) or "—")}</b><br>'
                       f'Inside expected UBL1 (6–81): <b>{esc(", ".join(in_ubl1) or "NONE")}</b></p>'
                       + verdict_html))

    # Stage 5 — multi-agent debate
    if HAVE_KEY:
        try:
            from agent.debate import (evidence_bundle, _ask, ADVOCATE_MD, ADVOCATE_NMR,
                                      JUDGE, _extract_json)
            from agent.llm_client import make_client
            client = make_client()
            facts = evidence_bundle()
            a_md = _ask(client, ADVOCATE_MD, facts)
            a_nmr = _ask(client, ADVOCATE_NMR, facts)
            verdict = _extract_json(_ask(client, JUDGE, facts,
                                         extra=f"\nMD said:\n{a_md}\n\nNMR said:\n{a_nmr}"))
            body = (f'<div class="adv md"><h3>🧬 MD advocate</h3><p>{esc(a_md)}</p></div>'
                    f'<div class="adv nmr"><h3>📚 NMR advocate</h3><p>{esc(a_nmr)}</p></div>'
                    f'<div class="judge"><h3>⚖️ Judge</h3><pre>{esc(json.dumps(verdict, indent=2, ensure_ascii=False))}</pre></div>')
        except Exception as e:
            body = f'<p class="src">debate stage failed: {esc(e)}</p>'
    else:
        body = '<p class="src">Set <code>DEEPSEEK_API_KEY</code> and re-run to generate the live debate.</p>'
    parts.append(stage(5, "Multi-agent debate (the highlight)", body))

    return "\n".join(parts)


CSS = """
body{font-family:-apple-system,Segoe UI,Roboto,sans-serif;max-width:880px;margin:2rem auto;
padding:0 1rem;color:#1a2230;line-height:1.5}
h1{border-bottom:3px solid #1d4ed8;padding-bottom:.3rem}
h2{margin-top:2rem;color:#0f2440}.num{display:inline-block;background:#1d4ed8;color:#fff;
border-radius:50%;width:1.7rem;height:1.7rem;text-align:center;line-height:1.7rem;
margin-right:.5rem;font-size:.9rem}
table{border-collapse:collapse;width:100%;margin:.6rem 0}th,td{border:1px solid #d3dae6;
padding:.35rem .6rem;text-align:left}th{background:#eef3fb}
.tag{display:inline-block;background:#e0f2fe;padding:.1rem .5rem;border-radius:.4rem;font-size:.85rem}
.src{color:#667;font-size:.85rem}
.flag{background:#fde8e8;border-left:5px solid #d33;padding:.8rem;border-radius:.3rem;font-weight:600}
.ok{background:#e7f6ee;border-left:5px solid #0a8;padding:.8rem;border-radius:.3rem}
.adv{border-left:4px solid #b45309;background:#fffaf2;padding:.2rem .9rem;margin:.6rem 0;border-radius:.3rem}
.adv.nmr{border-left-color:#0369a1;background:#f2f9ff}
.judge{border-left:4px solid #0f9d6b;background:#f1fbf6;padding:.2rem .9rem;border-radius:.3rem}
pre{white-space:pre-wrap;font-size:.85rem}
"""

TEMPLATE = """<!doctype html><html><head><meta charset="utf-8">
<title>FAT10–MAD2 Interface — Agentic Adjudication</title><style>{css}</style></head><body>
<h1>FAT10–MAD2 Interface — Agentic Adjudication</h1>
<p><i>Real MD evidence + literature/domain grounding + multi-agent debate. No experimental
FAT10–MAD2 complex exists, so the verdict flags a contradiction — it is not ground truth.</i></p>
{body}
<hr><p class="src">Generated by analysis/build_report.py — no Jupyter required.</p>
</body></html>"""


def main():
    out = Path("outputs"); out.mkdir(exist_ok=True)
    doc = TEMPLATE.format(css=CSS, body=build())
    (out / "report.html").write_text(doc, encoding="utf-8")
    print("WROTE outputs/report.html  (open in a browser)")
    d = gather_dossier()
    (out / "dossier.md").write_text(render_dossier(d), encoding="utf-8")
    (out / "dossier.json").write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n",
                                      encoding="utf-8")
    print(f"WROTE outputs/dossier.md  (verdict: {d['verdict']['verdict']}; "
          f"{d['n_sourced']} sourced, {d['n_pending']} pending)")
    print("LLM stages:", "ON" if HAVE_KEY else "OFF (set DEEPSEEK_API_KEY for literature+debate)")


if __name__ == "__main__":
    main()


# =========================================================================================
# T3 - the one-page defensible dossier
#
# One page a structural biologist can argue with. Every line carries what it rests on - a
# PDB entry, a PMID, or a named file in this repository - and a line with no source is
# marked `pending` rather than asserted. The verdict is three-way
# (supported | contradicted | insufficient) and names the sources it rests on.
#
# Evidence is kept PER PROTEIN throughout. Residue numbering is per-accession: comparing one
# protein's predicted residues against another protein's interface positions would be a
# category error that happens to produce plausible-looking overlaps.
#
# The FAT10-MAD2 verdict is `contradicted` and stays that way: the MD interface sits on the
# C-terminal region, the literature/NMR expectation is UBL1 6-81, and the two do not overlap.
# The dossier reports the disagreement; it does not pick a winner.
# =========================================================================================
# `method` is for a line computed by this repository rather than taken from a record: it
# carries the code that produced it and the database record its inputs came from. It is a
# weaker provenance than a PDB ID or a PMID and is labelled differently so a reader can tell.
SOURCE_KINDS = ("pdb", "pmid", "local_file", "method", "none")
OCCUPANCY_CORE = 0.5        # the persistent interface, as in Stage 4 above


def line(section: str, claim: str, source: str = "", source_kind: str = "none") -> dict:
    """One dossier line. No source -> `pending`, never an unsourced assertion."""
    if source_kind not in SOURCE_KINDS:
        raise ValueError(f"source_kind must be one of {SOURCE_KINDS}, not {source_kind!r}")
    sourced = bool(source.strip()) and source_kind != "none"
    return {"section": section, "claim": claim,
            "source": source.strip() if sourced else "",
            "source_kind": source_kind if sourced else "none",
            "status": "sourced" if sourced else "pending"}


def _nums(residues) -> list[int]:
    from agent.structures import residue_positions
    return residue_positions(residues)


def parse_range(value) -> list[int]:
    """`[6, 81]`, `"[6, 81]"`, `"6-81"`, `"6–81"` or `(6, 81)` -> the positions in between."""
    if value is None:
        return []
    if isinstance(value, (list, tuple)) and len(value) == 2:
        lo, hi = value
    else:
        m = re.match(r"\s*\[?\s*(\d+)\s*(?:,|-|–|to)\s*(\d+)\s*\]?\s*$", str(value))
        if not m:
            return []
        lo, hi = m.group(1), m.group(2)
    try:
        lo, hi = int(lo), int(hi)
    except (TypeError, ValueError):
        return []
    return list(range(lo, hi + 1)) if 0 < lo <= hi else []


def _cite_pdb(face: dict) -> str:
    ids = sorted({p.upper() for row in face.get("partners", []) for p in row.get("pdb_ids", [])})
    if not ids:
        return ""
    return f"PDB {', '.join(ids[:8])}" + (" ..." if len(ids) > 8 else "")


def predicted_lines(acc: str, pred: dict | None) -> list[dict]:
    """What the model says this protein's interface is."""
    sec = f"Predicted interface ({acc})"
    if not pred or not pred.get("residues"):
        why = (pred or {}).get("error") or "no prediction was supplied for this protein"
        return [line(sec, f"nothing to check: {why}")]
    pos = _nums(pred["residues"])
    src = (pred.get("source") or "").strip()
    method = f" ({pred['method']})" if pred.get("method") else ""
    return [line(sec, f"{len(pos)} residue(s): {', '.join(str(p) for p in pos)}{method}",
                 src, "local_file" if src else "none")]


def partner_face_lines(acc: str, face: dict | None, predicted_positions) -> list[dict]:
    """Does this protein use the same face when it binds other partners? (T6)"""
    sec = f"Same face with other partners ({acc})"
    if not face or face.get("status") == "pending":
        why = (face or {}).get("reason", "no partner-interface evidence was retrieved")
        return [line(sec, f"no comparison possible: {why}")]
    cite = _cite_pdb(face)
    if not cite:
        return [line(sec, "partner complexes were found but none reported a PDB entry")]
    recurrent = face.get("recurrent_residues") or []
    out = [line(sec, f"{face['n_partners']} other partner(s); {len(recurrent)} residue(s) lie in "
                     f"the interface against two or more of them", cite, "pdb")]
    if not predicted_positions:
        out.append(line(sec, "there is no predicted interface for this protein to compare "
                             "against that face", cite, "pdb"))
    elif not recurrent:
        out.append(line(sec, "no residue recurs across two or more partners, so there is no "
                             "reused face to compare the prediction against", cite, "pdb"))
    else:
        shared = sorted(set(recurrent) & set(predicted_positions))
        out.append(line(sec,
                        f"the prediction overlaps that reused face at {len(shared)} residue(s): "
                        f"{', '.join(str(p) for p in shared)}" if shared else
                        "the prediction does not touch the face this protein reuses with other "
                        "partners", cite, "pdb"))
    return out


def mutation_lines(acc: str, literature: dict | None, predicted_positions) -> list[dict]:
    """Has the literature mutated this protein's predicted residues?"""
    sec = f"Literature mutagenesis of those residues ({acc})"
    pmids = (literature or {}).get("pmids") or []
    text = (literature or {}).get("abstracts") or ""
    if not pmids:
        why = (literature or {}).get("error")
        return [line(sec, "no abstracts were retrieved, so whether these residues have been "
                          "mutated is unknown" + (f" ({why})" if why else ""))]
    cite = f"PMID {', '.join(pmids)}"
    if not predicted_positions:
        return [line(sec, "there are no predicted residues to look for", cite, "pmid")]
    if not text.strip():
        return [line(sec, "abstracts were listed but their text was not retrieved, so the "
                          "residues could not be checked", cite, "pmid")]
    mentioned = sorted({p for p in predicted_positions if re.search(rf"(?<!\d){p}(?!\d)", text)})
    if not mentioned:
        return [line(sec, "none of the predicted residues is mentioned anywhere in the retrieved "
                          "abstracts", cite, "pmid")]
    mutated = bool(re.search(r"mutat|substitut|alanine scan|\b[A-Z]\d+[A-Z]\b", text, re.I))
    verb = "and the abstracts discuss mutagenesis" if mutated else \
           "though no mutagenesis is described in them"
    return [line(sec, f"position(s) {', '.join(str(p) for p in mentioned)} appear in the "
                      f"retrieved abstracts, {verb}. A position number in free text is not "
                      f"proof that the residue was mutated - read the papers before relying "
                      f"on this line", cite, "pmid")]


def terminal_lines(acc: str, terminal: dict | None) -> list[dict]:
    """Does the terminal-proximity trap apply to this protein's prediction? (T1)"""
    sec = f"Terminal-proximity trap ({acc})"
    if not terminal or terminal.get("status") == "pending":
        why = (terminal or {}).get("reason", "the check did not run")
        return [line(sec, f"not assessed: {why}")]
    src = (terminal.get("basis") or "").strip()
    cite = (f"computed by agent/structures.py terminal_proximity_check; {src}; "
            f"sequence length {terminal.get('sequence_length')} from UniProt {acc}") if src else ""
    return [line(sec, terminal.get("reason", terminal["status"]), cite,
                 "method" if cite else "none")]


def verdict(predicted: dict, expected: dict | None, faces: dict) -> dict:
    """supported | contradicted | insufficient, judged on the protein the expectation is about."""
    exp_acc = (expected or {}).get("uniprot")
    exp_positions = parse_range((expected or {}).get("residue_range"))
    exp_source = ((expected or {}).get("source") or "").strip()
    exp_label = (expected or {}).get("expected_region") or (expected or {}).get("residue_range")

    def positions(acc):
        return _nums(((predicted or {}).get(acc) or {}).get("residues") or [])

    if not any(positions(a) for a in (predicted or {})):
        return {"verdict": "insufficient", "subject": None,
                "reason": "no interface was predicted, so there is nothing to support or "
                          "contradict", "rests_on": []}

    if exp_acc and exp_positions and exp_source:
        pos = positions(exp_acc)
        if not pos:
            return {"verdict": "insufficient", "subject": exp_acc,
                    "reason": f"an expected region ({exp_label}) is known for {exp_acc} but "
                              f"nothing was predicted for that protein",
                    "rests_on": [exp_source]}
        shared = sorted(set(pos) & set(exp_positions))
        if not shared:
            return {"verdict": "contradicted", "subject": exp_acc,
                    "reason": f"none of the {len(pos)} predicted residue(s) of {exp_acc} lies "
                              f"inside the expected region {exp_label}; the model and the "
                              f"literature/annotation disagree. This dossier reports the "
                              f"disagreement and does not choose between them",
                    "rests_on": [exp_source]}
        return {"verdict": "supported", "subject": exp_acc,
                "reason": f"the predicted interface of {exp_acc} overlaps the expected region "
                          f"{exp_label} at {len(shared)} residue(s)",
                "rests_on": [exp_source]}

    # No sourced expectation: the reused face is the only thing left, per protein.
    for acc, face in (faces or {}).items():
        if not face or face.get("status") == "pending":
            continue
        shared = sorted(set(face.get("recurrent_residues") or []) & set(positions(acc)))
        if shared:
            return {"verdict": "supported", "subject": acc,
                    "reason": f"no expected region is available, but {acc}'s predicted interface "
                              f"overlaps the face it reuses with other partners at "
                              f"{len(shared)} residue(s)",
                    "rests_on": [_cite_pdb(face)]}
    return {"verdict": "insufficient", "subject": None,
            "reason": "no sourced expected region, and no reused partner face overlaps the "
                      "prediction, so the evidence does not decide either way",
            "rests_on": []}


def build_dossier(*, pair: str, predicted: dict, expected: dict | None,
                  faces: dict, literature: dict | None, terminal: dict | None) -> dict:
    """Assemble the dossier from already-gathered, per-protein evidence (pure; no network)."""
    predicted = predicted or {}
    faces = faces or {}
    terminal = terminal or {}
    accs = list(dict.fromkeys(list(predicted) + list(faces)))
    lines: list[dict] = []
    for acc in accs:
        pos = _nums((predicted.get(acc) or {}).get("residues") or [])
        lines += predicted_lines(acc, predicted.get(acc))
        lines += partner_face_lines(acc, faces.get(acc), pos)
        lines += mutation_lines(acc, literature, pos)
        lines += terminal_lines(acc, terminal.get(acc))
    v = verdict(predicted, expected, faces)
    return {"pair": pair,
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "accessions": accs, "lines": lines, "verdict": v,
            "n_pending": sum(1 for x in lines if x["status"] == "pending"),
            "n_sourced": sum(1 for x in lines if x["status"] == "sourced")}


def render_dossier(d: dict) -> str:
    """Markdown, one page."""
    v = d["verdict"]
    L = [f"# Interface dossier — {d['pair']}", "",
         f"**Verdict: {v['verdict'].upper()}**"
         + (f" (about {v['subject']})" if v.get("subject") else "") + f" — {v['reason']}", ""]
    if v["rests_on"]:
        L += ["Rests on: " + "; ".join(x for x in v["rests_on"] if x), ""]
    L += [f"{d['n_sourced']} sourced line(s), {d['n_pending']} pending.", "",
          "| section | finding | source |", "|---|---|---|"]
    for x in d["lines"]:
        src = x["source"] if x["status"] == "sourced" else "**pending — no source**"
        L.append(f"| {x['section']} | {x['claim']} | {src} |")
    L += ["", "Every line above carries the evidence it rests on. A line marked `pending` is "
              "not a finding: it records that the check could not be made. `contradicted` "
              "means the sources disagree with the prediction, not that the prediction is "
              "wrong. Residue numbering is per UniProt accession and is never compared across "
              "proteins.",
          "",
          "A residue overlap with another complex is **not** evidence of the same binding "
          "mode. A ubiquitin-like modifier, for instance, presents its C-terminal diglycine "
          "to every enzyme that conjugates it, so a C-terminal overlap with a conjugation "
          "complex is expected and says nothing about non-covalent binding. Read the "
          "partner-face lines as 'these residues are at an interface in that entry', and "
          "open the entry before drawing anything further from it."]
    return "\n".join(L) + "\n"


def gather_dossier(case=None) -> dict:
    """Gather the evidence live, then build the dossier. Anything unreachable stays
    `pending`: no part of this falls back to a remembered value."""
    from agent import cases as cases_mod
    from agent.structures import terminal_proximity_check
    from agent import tools
    from agent.tools import get_partner_interfaces, validate_residues

    case = case or cases_mod.default_case()
    token = cases_mod.set_active_case(case)
    try:
        # The MD contact occupancy is FAT10's numbering, so it is a prediction for
        # uniprot_a only; the partner protein has no predicted interface here.
        predicted = {case.uniprot_a: {}, case.uniprot_b: {}}
        try:
            md = get_md_interface_scores()
            occ = md["occupancy"]
            # The PERSISTENT interface, the same definition Stage 4 of this report uses:
            # contacts held for at least half the trajectory. Transient low-occupancy
            # contacts are not the model's interface, and counting them here would quietly
            # turn the FAT10-MAD2 contradiction into an overlap (K31 and R60 are contacts at
            # low occupancy inside UBL1 while every persistent contact is C-terminal).
            core = sorted((k for k, v in occ.items() if v >= OCCUPANCY_CORE),
                          key=lambda k: -occ[k])
            predicted[case.uniprot_a] = {
                "residues": core,
                "source": md.get("source") or "analysis/md_interface_scores.json",
                "method": f"{md.get('method')}, occupancy >= {OCCUPANCY_CORE}",
                "transient_contacts_excluded": sorted(
                    k for k, v in occ.items() if v < OCCUPANCY_CORE)}
        except Exception as exc:
            predicted[case.uniprot_a] = {"residues": [], "error": f"{type(exc).__name__}: {exc}"}

        try:
            expected = get_expected_interface_region(case.uniprot_a)
        except Exception:
            expected = None

        faces, terminal = {}, {}
        for acc in (case.uniprot_a, case.uniprot_b):
            try:
                faces[acc] = get_partner_interfaces(acc)
            except Exception as exc:
                faces[acc] = {"status": "pending",
                              "reason": f"the partner query failed: {type(exc).__name__}"}
            residues = (predicted.get(acc) or {}).get("residues") or []
            seq_len = None
            if residues:
                checked = validate_residues(acc, residues)
                seq_len = checked.get("sequence_length")
            terminal[acc] = terminal_proximity_check(residues, seq_len)

        try:
            # Go through the agent's own tool, not straight to PubMed: for a benchmark pair
            # it removes the PMIDs of the papers reporting that pair's complex. Calling
            # search_pubmed directly here would reach around agent/leakage.py and pull in
            # exactly the papers the filter exists to withhold.
            lit = tools.search_literature()
            literature = {"pmids": lit.get("pmids") or [],
                          "abstracts": lit.get("abstracts") or ""}
            if lit.get("status") == "pending" or lit.get("error"):
                literature["error"] = lit.get("reason") or lit.get("error")
        except Exception as exc:
            literature = {"pmids": [], "error": f"{type(exc).__name__}"}
    finally:
        cases_mod.reset_active_case(token)

    out = build_dossier(pair=f"{case.name_a}–{case.name_b}", predicted=predicted,
                        expected=expected, faces=faces, literature=literature,
                        terminal=terminal)
    out["case"] = {"id": case.id, "uniprot_a": case.uniprot_a, "uniprot_b": case.uniprot_b,
                   "benchmark": bool(case.benchmark)}
    if case.benchmark:
        from agent import leakage
        guarded = leakage.guard(out, case)         # last net, as for every tool output
        if guarded is not out:
            return {"pair": out["pair"], "case": out["case"],
                    "generated_at": out["generated_at"], "lines": [], "n_sourced": 0,
                    "n_pending": 0,
                    "verdict": {"verdict": "insufficient", "subject": None, "rests_on": [],
                                "reason": "the dossier was withheld: it mentioned a complex "
                                          "held out for this pair"}}
    return out
