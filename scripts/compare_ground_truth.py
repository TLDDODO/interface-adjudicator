"""What changed when the ground truth moved from PISA to the PDBe graph API, and what the
already-submitted predictions score against the new truth.

No model is called. The predictions are the ones in results/benchmark.json, re-scored by
agent/scoring.py unchanged - the scoring rule is the same, only T changed.

    python scripts/compare_ground_truth.py
"""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path
from statistics import mean, median

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent import scoring                                                     # noqa: E402

OLD = "docs/benchmark_evidence/evidence_pisa_2026-09-26.json"
NEW = "docs/benchmark_evidence/evidence.json"


def segments(residues) -> list[tuple[int, int]]:
    """Contiguous runs, so a truth interface can be described by how many pieces it is in."""
    out: list[list[int]] = []
    for r in sorted(set(residues)):
        if out and r == out[-1][1] + 1:
            out[-1][1] = r
        else:
            out.append([r, r])
    return [(a, b) for a, b in out]


def shape(residues) -> dict:
    rs = sorted(set(residues))
    segs = segments(rs)
    return {"n": len(rs), "span": (rs[-1] - rs[0] + 1) if rs else 0, "segments": len(segs),
            "first": rs[0] if rs else None, "last": rs[-1] if rs else None}


def truths(path: Path) -> dict:
    ev = json.loads(path.read_text(encoding="utf-8"))
    return {pdb: {acc: p["interface_residues"] for acc, p in case["proteins"].items()}
            for pdb, case in ev["cases"].items()}, ev.get("interface_source", "pisa-xml")


def by_case_id(bench: dict) -> dict:
    return {c["id"]: c for c in bench["cases"]}


def rescore(bench: dict, old_t: dict, new_t: dict) -> dict:
    """Re-score every committed agent run against both truths. Only T differs."""
    out = {}
    for case in bench["cases"]:
        pdb = case["ground_truth_pdb"]
        if pdb not in new_t:
            continue
        rows = []
        for i, run in enumerate(case["agent"]["runs"]):
            regions = run.get("predicted_regions")
            o = scoring.score_case(regions, old_t[pdb])
            n = scoring.score_case(regions, new_t[pdb])
            rows.append({"run": i, "old": o["score"], "new": n["score"],
                         "old_per_protein": {k: v["hit"] for k, v in o["per_protein"].items()},
                         "new_per_protein": {k: v["hit"] for k, v in n["per_protein"].items()},
                         "detail": {k: {"recall": n["per_protein"][k].get("recall"),
                                        "span_ratio": n["per_protein"][k].get("span_ratio")}
                                    for k in n["per_protein"]}})
        out[case["id"]] = {
            "pdb": pdb, "runs": rows,
            "old_mean": mean(r["old"] for r in rows) if rows else None,
            "new_mean": mean(r["new"] for r in rows) if rows else None,
            "recorded_mean": case["agent"]["mean_score"]}
    return out


def build(old_path: Path, new_path: Path, bench_path: Path) -> dict:
    old_t, old_src = truths(old_path)
    new_t, new_src = truths(new_path)
    bench = json.loads(bench_path.read_text(encoding="utf-8"))
    ids = {c["ground_truth_pdb"]: c["id"] for c in bench["cases"]}
    shapes = []
    for pdb in sorted(new_t):
        for acc in sorted(new_t[pdb]):
            o, n = shape(old_t[pdb][acc]), shape(new_t[pdb][acc])
            kept = len(set(new_t[pdb][acc]) & set(old_t[pdb][acc]))
            shapes.append({
                "case": ids.get(pdb, pdb), "pdb": pdb, "uniprot": acc, "old": o, "new": n,
                "shared": kept,
                "recall_of_old": round(kept / o["n"], 4) if o["n"] else None,
                "precision_against_old": round(kept / n["n"], 4) if n["n"] else None,
                "d_n": n["n"] - o["n"], "d_span": n["span"] - o["span"],
                "d_segments": n["segments"] - o["segments"]})
    scores = rescore(bench, old_t, new_t)
    all_old = [r["old"] for c in scores.values() for r in c["runs"]]
    all_new = [r["new"] for c in scores.values() for r in c["runs"]]
    return {
        "old_source": old_src, "new_source": new_src,
        "old_file": str(old_path.relative_to(ROOT)), "new_file": str(new_path.relative_to(ROOT)),
        "benchmark_generated_at": bench.get("generated_at"),
        "shapes": shapes, "scores": scores,
        "overall": {
            "old_mean": round(mean(all_old), 4) if all_old else None,
            "new_mean": round(mean(all_new), 4) if all_new else None,
            "n_runs": len(all_new),
            "old_protein_hits": sum(1 for c in scores.values() for r in c["runs"]
                                    for v in r["old_per_protein"].values() if v == 1),
            "new_protein_hits": sum(1 for c in scores.values() for r in c["runs"]
                                    for v in r["new_per_protein"].values() if v == 1),
            "protein_verdicts": sum(len(r["new_per_protein"]) for c in scores.values()
                                    for r in c["runs"])}}


def render(d: dict) -> str:
    L = ["# Ground truth: PISA -> PDBe graph API", "",
         f"Old: `{d['old_file']}` (`{d['old_source']}`) · New: `{d['new_file']}` "
         f"(`{d['new_source']}`)", "",
         "The scoring rule did not change. `agent/scoring.py` is untouched: RECALL_MIN 0.5, "
         "MAX_SPAN_RATIO 2.0, per-protein 0 / 0.5 / 1. Only T changed.", "",
         "## 1. How each truth interface changed", "",
         "| case | protein | residues | span(T) | segments | shared | recall of old | precision vs old |",
         "|---|---|---|---|---|---|---|---|"]
    for s in d["shapes"]:
        L.append(
            f"| {s['case']} | {s['uniprot']} | {s['old']['n']} → {s['new']['n']} "
            f"({s['d_n']:+d}) | {s['old']['span']} → {s['new']['span']} ({s['d_span']:+d}) | "
            f"{s['old']['segments']} → {s['new']['segments']} ({s['d_segments']:+d}) | "
            f"{s['shared']} | {s['recall_of_old']} | {s['precision_against_old']} |")
    o = d["overall"]
    L += ["", "## 2. The already-submitted predictions, re-scored against the new truth", "",
          "Same predictions, same scoring rule, different T. No run was repeated.", "",
          "| case | old truth | new truth |", "|---|---|---|"]
    for cid, c in d["scores"].items():
        L.append(f"| {cid} | {c['old_mean']:.3f} | {c['new_mean']:.3f} |")
    L += [f"| **overall** | **{o['old_mean']:.4f}** | **{o['new_mean']:.4f}** |", "",
          f"Protein-level hits: {o['old_protein_hits']}/{o['protein_verdicts']} → "
          f"{o['new_protein_hits']}/{o['protein_verdicts']}, over {o['n_runs']} recorded runs "
          f"(benchmark generated {d['benchmark_generated_at']}).", "",
          "Reproduce: `python scripts/compare_ground_truth.py`"]
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--old", default=OLD)
    ap.add_argument("--new", default=NEW)
    ap.add_argument("--benchmark", default="results/benchmark.json")
    ap.add_argument("--out", default="results")
    args = ap.parse_args(argv)
    d = build(ROOT / args.old, ROOT / args.new, ROOT / args.benchmark)
    out = ROOT / args.out
    out.mkdir(parents=True, exist_ok=True)
    (out / "ground_truth_change.json").write_text(json.dumps(d, indent=2), encoding="utf-8")
    (out / "ground_truth_change.md").write_text(render(d), encoding="utf-8")
    print(f"old {d['overall']['old_mean']} -> new {d['overall']['new_mean']} "
          f"over {d['overall']['n_runs']} runs; wrote results/ground_truth_change.{{json,md}}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
