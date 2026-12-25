"""Why two benchmark corpora hold no passage that states an interface residue range.

Decides between the two candidate causes before anything is changed: the query is wrong, or
PubMed has nothing. Prints the committed query and what it returns, then a set of broader and
narrower variants, then what the committed full-text corpus holds for the same cases, then the
leak filter's withheld set read straight out of agent/leakage.py.

    python scripts/diagnose_empty_corpora.py              # live; hits PubMed
    python scripts/diagnose_empty_corpora.py --offline    # committed corpora and leak set only

Findings are written up in results/empty_corpora_diagnosis.md. Nothing here changes any file.
"""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent import cases as C, leakage, rag  # noqa: E402

CASES = {"fat10_mad2": "cases/fat10_mad2.yaml", "b2cl1_bak": "benchmark/b2cl1_bak.yaml"}
VARIANTS = {
    "fat10_mad2": ["FAT10 MAD2", "FAT10 MAD2 binding interface residues",
                   "FAT10 ubiquitin-like protein binding interface residues mutagenesis",
                   "FAT10", "FAT10 ubiquitin-like modifier"],
    "b2cl1_bak": ["Bcl-xL BAK BH3 binding interface residues",
                  "Bcl-xL Bak crystal structure binding interface residues mutagenesis",
                  "Bcl-xL Bak", "BCL2L1 BAK1", "Bcl-xL BH3 peptide complex",
                  "Bak BH3 Bcl-xL residues"],
}


def _with_range(records) -> int:
    return sum(1 for r in records if rag.spans(r.get("text", ""), require_context=True))


def probe(query: str, exclude) -> tuple[int, int]:
    """(articles returned, how many state a residue range). Live."""
    from agent.literature import search_pubmed
    pmids, _ = search_pubmed(query, retmax=25, exclude_pmids=exclude)
    if not pmids:
        return 0, 0
    return len(pmids), _with_range(rag.parse_records(rag.fetch_pubmed_xml(pmids)))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="skip every PubMed call")
    args = ap.parse_args(argv)

    for cid, path in CASES.items():
        case = C.load_case(str(ROOT / path))
        held = sorted(leakage.co_complex_pmids(case)) if case.benchmark else []
        print("=" * 74)
        print(f"{cid}   (benchmark={case.benchmark}; "
              f"{'scored by run_benchmark.py' if case.benchmark else 'CASE STUDY, not scored'})")
        print(f"  committed query : {case.literature_query!r}")
        if not args.offline:
            n, r = probe(case.literature_query, tuple(held))
            print(f"  returns         : {n} articles, {r} stating a residue range")
            for q in VARIANTS[cid]:
                n, r = probe(q, tuple(held))
                print(f"      {n:>3} returned, {r:>2} with a range   {q!r}")
        if held:
            entries = leakage._committed(case).get("co_complex_pmids", {})
            print("  withheld by the leak filter - agent/leakage.py withholds the papers that")
            print("  report an experimental complex of the pair, so a PDB entry's primary")
            print("  citation is NOT an available route for a benchmark case:")
            for pmid in held:
                print(f"      PMID {pmid} reports {', '.join(entries.get(pmid, []))}")
    print("=" * 74)

    for name in ("corpus_cache.json", "corpus_cache_fulltext.json"):
        path = ROOT / "results" / name
        if not path.exists():
            print(f"{name}: not built")
            continue
        d = json.loads(path.read_text(encoding="utf-8"))
        print(f"{name}:")
        for cid in CASES:
            c = (d.get("cases") or {}).get(cid)
            if not c:
                print(f"  {cid:<12} not in this corpus")
                continue
            chunks = c["chunks"]
            print(f"  {cid:<12} {len(chunks):>4} chunks, "
                  f"{_with_range(chunks):>3} state a residue range, "
                  f"{len(c['relevant_ids']):>2} labelled relevant")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
