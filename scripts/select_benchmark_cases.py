"""Execute the selection rule in docs/benchmark_design.md section 11. No judgement calls.

The rule was committed before this script existed and before any candidate was looked at;
this file only executes it. Candidates are walked in PDB-ID ascending order and accepted
when they pass every criterion, until 20 are accepted.

    python scripts/select_benchmark_cases.py --n 20 --out results/case_selection.json

Network only: PDBe search, PDBe SIFTS, PISA, UniProt. No model is called.
"""
from __future__ import annotations
import argparse
import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "docs/benchmark_evidence"))
import pdbe_helpers as E                                                      # noqa: E402

SEARCH = "https://www.ebi.ac.uk/pdbe/search/pdb/select?"
# Section 11.2. Criterion (e), the PISA interface-area floor, was removed on 2026-12-25:
# the PDBe graph API reports no area, so it could not be evaluated and left the rule
# unexecutable. Section 11.2.1 states what that costs - criterion (f) below is the surviving
# filter against crystal-packing artefacts and is weaker than an area floor.
MIN_LEN, MAX_LEN = 50, 1000
MIN_INTERFACE_RESIDUES = 10
MAX_RESOLUTION = 3.0
# Section 11.3
MAX_PER_ACCESSION = 2
MAX_PER_FAMILY = 5
EXISTING = [("P24941", "P20248"), ("P01112", "P04049"), ("Q00987", "P04637"),
            ("Q07817", "Q16611"), ("P12004", "P38936")]
EXISTING_PAIRS = {frozenset(p) for p in EXISTING}

ACC_RE = re.compile(r"^[OPQ][0-9][A-Z0-9]{3}[0-9]$|^[A-NR-Z][0-9]([A-Z][A-Z0-9]{2}[0-9]){1,2}$")
_uni_cache: dict[str, dict | None] = {}


def normalise(accs) -> set[str]:
    """Base accessions only: isoform suffixes dropped, PRO_ chain ids and anything that is
    not an accession discarded."""
    out = set()
    for a in accs or []:
        base = str(a).split("-")[0]
        if ACC_RE.match(base):
            out.add(base)
    return out


def uniprot(acc: str) -> dict | None:
    """Reviewed human entry, with length and Pfam families; None when it is neither."""
    if acc in _uni_cache:
        return _uni_cache[acc]
    try:
        j = json.loads(E.get(f"https://rest.uniprot.org/uniprotkb/{acc}.json"))
    except Exception:
        _uni_cache[acc] = None
        return None
    reviewed = j.get("entryType", "").lower().startswith("uniprotkb reviewed")
    organism = (j.get("organism") or {}).get("taxonId")
    got = None
    if reviewed and organism == 9606:
        got = {"acc": acc, "id": j["uniProtkbId"], "length": j["sequence"]["length"],
               "pfam": sorted({x["id"] for x in j.get("uniProtKBCrossReferences", [])
                               if x.get("database") == "Pfam"}),
               "name": (j["proteinDescription"].get("recommendedName", {})
                        .get("fullName", {}).get("value"))}
    _uni_cache[acc] = got
    return got


def candidates(rows: int = 1000):
    """PDB entries in ascending ID order, grouped from the per-entity search rows."""
    query = ('organism_scientific_name:"Homo sapiens" AND '
             f'((experimental_method:"X-ray diffraction" AND resolution:[0 TO {MAX_RESOLUTION}])'
             ' OR experimental_method:"Solution NMR")')
    start, current, accs, meta = 0, None, set(), {}
    while True:
        url = SEARCH + urllib.parse.urlencode({
            "q": query, "fl": "pdb_id,uniprot_accession,resolution,experimental_method",
            "rows": str(rows), "start": str(start), "sort": "pdb_id asc", "wt": "json"})
        docs = json.loads(E.get(url))["response"]["docs"]
        if not docs:
            break
        for d in docs:
            pid = d["pdb_id"].upper()
            if pid != current:
                if current:
                    yield current, accs, meta
                current, accs, meta = pid, set(), d
            accs |= normalise(d.get("uniprot_accession"))
        start += rows
    if current:
        yield current, accs, meta


def interface_sizes(pdb: str, a: str, b: str):
    """Per-protein interface residue counts, by exactly the code that now builds the ground
    truth: pdbe_helpers.graph_interface, including its residue-name check against the UniProt
    sequence. No area is returned - the graph API does not report one, which is why criterion
    (e) was removed (section 11.2.1)."""
    counts, chains = {}, {}
    for acc, partner in ((a, b), (b, a)):
        keep, _drop, _checked, chs = E.graph_interface(pdb, acc, partner)
        counts[acc] = len(keep)
        chains[acc] = ",".join(chs) or None
    if not any(counts.values()):
        return None
    return {"area": None, "interface_id": None, "counts": counts, "chains": chains}


def select(n: int, limit: int, log) -> dict:
    accepted, rejected, errors = [], {}, []
    seen_acc: dict[str, int] = {}
    seen_fam: dict[str, int] = {}
    walked = 0

    def note(reason):
        rejected[reason] = rejected.get(reason, 0) + 1

    for pdb, accs, meta in candidates():
        walked += 1
        if walked > limit:
            break
        if len(accs) != 2:
            note("not exactly 2 distinct UniProt accessions")
            continue
        a, b = sorted(accs)
        if frozenset((a, b)) in EXISTING_PAIRS:
            note("pair already in the benchmark")
            continue
        ua, ub = uniprot(a), uniprot(b)
        if not ua or not ub:
            note("an accession is not a reviewed human entry")
            continue
        if not all(MIN_LEN <= u["length"] <= MAX_LEN for u in (ua, ub)):
            note("sequence length outside 50-1000")
            continue
        if any(seen_acc.get(x, 0) >= MAX_PER_ACCESSION for x in (a, b)):
            note("an accession already appears in 2 accepted cases")
            continue
        fams = sorted(set(ua["pfam"]) | set(ub["pfam"]))
        if any(seen_fam.get(f, 0) >= MAX_PER_FAMILY for f in fams):
            note("a Pfam family already appears in 5 accepted cases")
            continue
        try:
            itf = interface_sizes(pdb, a, b)
        except Exception as exc:
            errors.append({"pdb": pdb, "stage": "pisa", "error": f"{type(exc).__name__}: {exc}"[:200]})
            note("interface could not be computed")
            continue
        if not itf:
            note("no interface residues are reported between the two proteins")
            continue
        if min(itf["counts"].values()) < MIN_INTERFACE_RESIDUES:
            note("fewer than 10 interface residues on one protein")
            continue
        accepted.append({"pdb": pdb, "uniprot_a": a, "uniprot_b": b,
                         "name_a": ua["id"].split("_")[0], "name_b": ub["id"].split("_")[0],
                         "length_a": ua["length"], "length_b": ub["length"],
                         "resolution": meta.get("resolution"),
                         "method": meta.get("experimental_method"),
                         "pisa_interface_id": itf["interface_id"], "int_area": itf["area"],
                         "n_interface_a": itf["counts"][a], "n_interface_b": itf["counts"][b],
                         "pfam": fams})
        for x in (a, b):
            seen_acc[x] = seen_acc.get(x, 0) + 1
        for f in fams:
            seen_fam[f] = seen_fam.get(f, 0) + 1
        log(f"[{len(accepted):2d}/{n}] {pdb} {a}/{b} "
            f"residues {itf['counts'][a]}/{itf['counts'][b]}")
        if len(accepted) >= n:
            break
    return {"rule": "docs/benchmark_design.md section 11", "walked": walked,
            "accepted": accepted, "rejected_counts": rejected, "errors": errors}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--limit", type=int, default=4000, help="entries walked before giving up")
    ap.add_argument("--out", default="results/case_selection.json")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)
    log = (lambda *a: None) if args.quiet else (lambda m: print(m, flush=True))
    got = select(args.n, args.limit, log)
    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(got, indent=2), encoding="utf-8")
    print(f"accepted {len(got['accepted'])} of {args.n} after walking {got['walked']} entries "
          f"-> {args.out}")
    return 0 if len(got["accepted"]) == args.n else 1


if __name__ == "__main__":
    raise SystemExit(main())
