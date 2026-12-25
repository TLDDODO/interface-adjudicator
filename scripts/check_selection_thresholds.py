"""Check every threshold in docs/benchmark_design.md section 11 against the cases already in
the benchmark, under whichever ground truth is committed.

A selection rule that would exclude a case from its own set is broken. The thresholds were
calibrated against the PISA truth; that truth was rebuilt on the PDBe graph API and lost 26%
of its residues, so each one has to be rechecked and its margin made visible.

    python scripts/check_selection_thresholds.py            # exits 1 if any case is excluded
    python scripts/check_selection_thresholds.py --json

No model is called and no network request is made: this reads the committed evidence file.
"""
from __future__ import annotations
import argparse
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "docs/benchmark_evidence"))
_spec = importlib.util.spec_from_file_location(
    "select_benchmark_cases", ROOT / "scripts/select_benchmark_cases.py")
sel = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sel)

EVIDENCE = "docs/benchmark_evidence/evidence.json"


def check(evidence: dict) -> dict:
    """One row per threshold: the limit, the worst value among the committed cases, and the
    margin. A negative margin means the rule excludes one of its own cases."""
    cases = evidence["cases"]
    sides = [(pdb, acc, p) for pdb, c in cases.items() for acc, p in c["proteins"].items()]
    rows = []

    res = [(pdb, c.get("resolution")) for pdb, c in cases.items() if c.get("resolution") is not None]
    worst_res = max(res, key=lambda x: x[1]) if res else None
    rows.append({"criterion": "c", "what": "resolution <= 3.0 A (X-ray; NMR exempt)",
                 "limit": sel.MAX_RESOLUTION,
                 "worst": worst_res[1] if worst_res else None,
                 "worst_case": worst_res[0] if worst_res else None,
                 "margin": round(sel.MAX_RESOLUTION - worst_res[1], 3) if worst_res else None,
                 "unit": "A"})

    shortest = min(sides, key=lambda s: s[2]["length"])
    longest = max(sides, key=lambda s: s[2]["length"])
    rows.append({"criterion": "d-low", "what": f"length >= {sel.MIN_LEN}", "limit": sel.MIN_LEN,
                 "worst": shortest[2]["length"], "worst_case": f"{shortest[0]} {shortest[1]}",
                 "margin": shortest[2]["length"] - sel.MIN_LEN, "unit": "residues"})
    rows.append({"criterion": "d-high", "what": f"length <= {sel.MAX_LEN}", "limit": sel.MAX_LEN,
                 "worst": longest[2]["length"], "worst_case": f"{longest[0]} {longest[1]}",
                 "margin": sel.MAX_LEN - longest[2]["length"], "unit": "residues"})

    areas = [(pdb, c.get("int_area")) for pdb, c in cases.items() if c.get("int_area") is not None]
    rows.append({"criterion": "e", "what": "interface area (REMOVED 2026-12-25)",
                 "limit": None, "worst": min(a for _, a in areas) if areas else None,
                 "worst_case": None, "margin": None, "unit": "A^2",
                 "note": "removed: the graph API reports no area. Section 11.2.1."})

    smallest = min(sides, key=lambda s: s[2]["n_interface_residues"])
    rows.append({"criterion": "f", "what": f"interface residues >= {sel.MIN_INTERFACE_RESIDUES}",
                 "limit": sel.MIN_INTERFACE_RESIDUES,
                 "worst": smallest[2]["n_interface_residues"],
                 "worst_case": f"{smallest[0]} {smallest[1]}",
                 "margin": smallest[2]["n_interface_residues"] - sel.MIN_INTERFACE_RESIDUES,
                 "unit": "residues"})

    # (h) and (i) are caps on the selected set, not on a case, so they cannot exclude an
    # existing case. Reported so the whole rule is accounted for.
    accs = [acc for _, acc, _ in sides]
    rows.append({"criterion": "h", "what": f"an accession in <= {sel.MAX_PER_ACCESSION} cases",
                 "limit": sel.MAX_PER_ACCESSION,
                 "worst": max(accs.count(a) for a in set(accs)), "worst_case": None,
                 "margin": sel.MAX_PER_ACCESSION - max(accs.count(a) for a in set(accs)),
                 "unit": "cases"})

    excluded = [r for r in rows if r["margin"] is not None and r["margin"] < 0]
    return {"interface_source": evidence.get("interface_source", "pisa-xml"),
            "fetched": evidence.get("fetched"), "n_cases": len(cases), "rows": rows,
            "excluded": excluded, "ok": not excluded}


def render(d: dict) -> str:
    L = [f"Ground truth: {d['interface_source']} (fetched {d['fetched']}), {d['n_cases']} cases",
         "",
         f"{'crit':<7} {'threshold':<42} {'limit':>8} {'worst':>8} {'margin':>8}",
         "-" * 78]
    for r in d["rows"]:
        lim = "-" if r["limit"] is None else f"{r['limit']:g}"
        wor = "-" if r["worst"] is None else f"{r['worst']:g}"
        mar = "-" if r["margin"] is None else f"{r['margin']:+g}"
        L.append(f"{r['criterion']:<7} {r['what']:<42} {lim:>8} {wor:>8} {mar:>8}"
                 + (f"   ({r['worst_case']})" if r.get("worst_case") else ""))
        if r.get("note"):
            L.append(f"        {r['note']}")
    L.append("")
    if d["ok"]:
        L.append("every threshold still admits all five committed cases")
    else:
        for r in d["excluded"]:
            L.append(f"EXCLUDES ITS OWN CASE: criterion {r['criterion']} "
                     f"({r['worst_case']} at {r['worst']} vs limit {r['limit']})")
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--evidence", default=EVIDENCE)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    d = check(json.loads((ROOT / args.evidence).read_text(encoding="utf-8")))
    print(json.dumps(d, indent=2) if args.json else render(d))
    return 0 if d["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
