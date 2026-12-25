"""Every MISSED protein-level benchmark verdict, one row each, with the numbers behind it.

    python scripts/run_failure_analysis_v2.py [--arm agent] [--benchmark results/benchmark.json]

Writes results/failure_analysis_v2.{json,md}. Analysis only: it adds no behaviour, changes no
score, and re-derives each verdict from agent/scoring.py rather than trusting the stored one -
if a re-derived verdict disagrees with the recorded one, that is reported as a discrepancy
instead of being smoothed over.

Where run_failure_analysis.py counts the four classes, this lists the individual misses with
the predicted interval, the true interval, the actual recall, |R| against span(T), and what
specifically failed - the detail needed to decide whether a miss is a retrieval problem, a
reasoning problem, or a submission-format problem.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent import cases as case_mod                                        # noqa: E402
from agent.scoring import MAX_SPAN_RATIO, RECALL_MIN, score_protein        # noqa: E402


def intervals(regions, accession: str) -> list[tuple[int, int]]:
    """The submitted ranges for one accession, merged where they touch or overlap."""
    raw = []
    for r in regions or []:
        try:
            if r["uniprot"] != accession:
                continue
            lo, hi = int(r["start"]), int(r["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if lo >= 1 and hi >= lo:
            raw.append((lo, hi))
    raw.sort()
    merged: list[tuple[int, int]] = []
    for lo, hi in raw:
        if merged and lo <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
        else:
            merged.append((lo, hi))
    return merged


def as_text(ivals) -> str:
    return ", ".join(f"{lo}-{hi}" for lo, hi in ivals) if ivals else "(none submitted)"


def true_intervals(residues) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for r in sorted(set(residues)):
        if out and r == out[-1][1] + 1:
            out[-1] = (out[-1][0], r)
        else:
            out.append((r, r))
    return out


def feature_origin(accession: str, ivals, features) -> dict:
    """Whether a submitted interval is a UniProt feature range rather than an interface.

    `get_expected_interface_region` hands a benchmark pair the live UniProt domain / region /
    motif table, labelled "annotations, NOT a known interface". If a submitted interval is
    exactly a feature's range, or exactly the enclosing span of several, the agent copied the
    annotation instead of predicting the contact surface - which is a derivation failure, not
    a retrieval one. This is computed, not inferred from the coincidence.
    """
    if not ivals or not features:
        return {"verdict": "no features to compare"}
    exact = []
    for lo, hi in ivals:
        for f in features:
            if (f.get("start"), f.get("end")) == (lo, hi):
                exact.append(f"{f.get('type')} \"{f.get('description')}\" {lo}-{hi}")
    if exact:
        return {"verdict": "copied a UniProt feature range verbatim", "features": exact}
    lo, hi = min(i[0] for i in ivals), max(i[1] for i in ivals)
    inside = [f for f in features
              if f.get("start") is not None and f.get("end") is not None
              and lo <= f["start"] and f["end"] <= hi]
    if len(inside) >= 2:
        spanned = sorted(inside, key=lambda f: f["start"])
        if spanned[0]["start"] == lo and spanned[-1]["end"] == hi:
            return {"verdict": "merged several UniProt features into one enclosing interval",
                    "features": [f"{f.get('type')} \"{f.get('description')}\" "
                                 f"{f['start']}-{f['end']}" for f in spanned]}
        return {"verdict": "spans several UniProt features",
                "features": [f"{f.get('type')} \"{f.get('description')}\" "
                             f"{f['start']}-{f['end']}" for f in spanned]}
    return {"verdict": "does not match the UniProt feature table"}


def classify(run: dict, accession: str, sc: dict, ivals) -> tuple[str, str]:
    """(class, the specific reason) for one missed protein-level verdict."""
    if run.get("error"):
        return "parse_failure", f"the run errored: {str(run['error'])[:120]}"
    regions = run.get("predicted_regions")
    if regions is None or not isinstance(regions, list):
        return "parse_failure", "the run submitted no predicted_regions at all"
    if not ivals:
        named = [r for r in regions if isinstance(r, dict) and r.get("uniprot") == accession]
        if named:
            return "parse_failure", (f"submitted {len(named)} entry/entries for this accession "
                                     f"that the scorer could not read: {named[:2]}")
        return "no_evidence", ("a well-formed submission that contains no region for this "
                               "protein")
    ratio = sc["predicted_length"] / sc["true_span"]
    over_span = sc["predicted_length"] > MAX_SPAN_RATIO * sc["true_span"]
    under_recall = sc["recall"] < RECALL_MIN
    if over_span and under_recall:
        return "span_exceeded", (f"both guards failed: |R|={sc['predicted_length']} is "
                                 f"{ratio:.2f}x span(T)={sc['true_span']} (limit "
                                 f"{MAX_SPAN_RATIO}) and recall {sc['recall']:.3f} < "
                                 f"{RECALL_MIN}")
    if over_span:
        return "span_exceeded", (f"recall {sc['recall']:.3f} passes, but |R|="
                                 f"{sc['predicted_length']} is {ratio:.2f}x span(T)="
                                 f"{sc['true_span']} (limit {MAX_SPAN_RATIO})")
    if under_recall:
        return "range_shift", (f"|R|={sc['predicted_length']} is within the span limit "
                               f"({ratio:.2f}x), but recall {sc['recall']:.3f} < {RECALL_MIN}")
    return "parse_failure", "a miss these rules cannot explain - recorded for inspection"


def uniprot_features(accession: str, offline: bool) -> list:
    if offline:
        return []
    try:
        from agent.tools import _uniprot_features
        got = _uniprot_features(accession)
        return got if isinstance(got, list) else (got or {}).get("features") or []
    except Exception:
        return []


def analyse(bench: dict, arm: str, offline: bool = False) -> dict:
    misses, discrepancies = [], []
    feature_cache: dict = {}
    counts: Counter = Counter()
    by_case: dict = defaultdict(Counter)
    total = 0
    loaded = {c.id: c for c in case_mod.load_benchmark()}

    for case in bench.get("cases", []):
        cid = case["id"]
        spec = loaded.get(cid)
        truth = (spec.ground_truth or {}).get("interface_residues", {}) if spec else {}
        for idx, run in enumerate(case.get(arm, {}).get("runs", [])):
            for accession, recorded in (run.get("per_protein") or {}).items():
                total += 1
                residues = truth.get(accession) or []
                sc = (score_protein(run.get("predicted_regions"), accession, residues)
                      if residues else dict(recorded))
                if residues and bool(sc["hit"]) != bool(recorded.get("hit")):
                    discrepancies.append({"case": cid, "run": idx, "uniprot": accession,
                                          "recorded_hit": recorded.get("hit"),
                                          "rederived_hit": sc["hit"]})
                if sc["hit"]:
                    counts["none"] += 1
                    by_case[cid]["none"] += 1
                    continue
                ivals = intervals(run.get("predicted_regions"), accession)
                cls, reason = classify(run, accession, sc, ivals)
                if accession not in feature_cache:
                    feature_cache[accession] = uniprot_features(accession, offline)
                origin = feature_origin(accession, ivals, feature_cache[accession])
                counts[cls] += 1
                by_case[cid][cls] += 1
                t_ivals = true_intervals(residues)
                misses.append({
                    "case": cid, "run": idx, "uniprot": accession,
                    "protein": (spec.name_a if spec and spec.uniprot_a == accession
                                else spec.name_b if spec else accession),
                    "predicted": as_text(ivals),
                    "predicted_segments": len(ivals),
                    "predicted_length": sc["predicted_length"],
                    "true_interval": f"{min(residues)}-{max(residues)}" if residues else "?",
                    "true_segments": len(t_ivals),
                    "true_residues": len(residues),
                    "true_span": sc["true_span"],
                    "recall": round(sc["recall"], 4),
                    "recall_min": RECALL_MIN,
                    "span_ratio": round(sc["predicted_length"] / sc["true_span"], 3)
                    if sc["true_span"] else None,
                    "max_span_ratio": MAX_SPAN_RATIO,
                    "class": cls, "reason": reason,
                    "feature_origin": origin,
                    "tools": run.get("tools") or [],
                })
    return {"generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "benchmark_generated_at": bench.get("generated_at"),
            "model": bench.get("model"), "arm": arm,
            "runs_per_case": bench.get("runs_per_case"),
            "verdicts_total": total, "counts": dict(counts),
            "by_case": {k: dict(v) for k, v in by_case.items()},
            "discrepancies": discrepancies, "misses": misses}


def render(data: dict) -> str:
    L = [f"# Missed protein-level verdicts ({data['arm']} arm)", "",
         f"Model `{data['model']}`, {data['runs_per_case']} run(s) per case; benchmark "
         f"generated {data['benchmark_generated_at']}; this analysis "
         f"{data['generated_at']}.", "",
         f"**{data['verdicts_total']} protein-level verdicts**, of which "
         f"**{data['verdicts_total'] - data['counts'].get('none', 0)} missed**. Every verdict "
         f"below is re-derived from `agent/scoring.py`, not read back from the benchmark, so "
         f"the numbers and the classes cannot drift apart.", ""]
    if data["discrepancies"]:
        L += [f"**{len(data['discrepancies'])} verdict(s) disagree with the recorded hit "
              f"flag** — listed in the JSON under `discrepancies`.", ""]
    else:
        L += ["Every re-derived verdict agrees with the one the benchmark recorded.", ""]
    L += ["| class | count | what it means |", "|---|---|---|"]
    meanings = {
        "range_shift": f"within the span limit, but recall < {RECALL_MIN}",
        "span_exceeded": f"|R| > {MAX_SPAN_RATIO} x span(T), whatever the recall",
        "no_evidence": "a well-formed submission with no region for this protein",
        "parse_failure": "no readable submission for this protein",
    }
    for cls in ("span_exceeded", "range_shift", "no_evidence", "parse_failure"):
        L.append(f"| `{cls}` | {data['counts'].get(cls, 0)} | {meanings[cls]} |")
    L += [f"| `none` (hit) | {data['counts'].get('none', 0)} | no failure to attribute |", ""]

    L += ["## Every missed verdict", "",
          "`|R|` is the number of residues predicted (the union of the submitted ranges, which "
          "is why a multi-segment prediction is not penalised for the gaps between its "
          "segments). `span(T)` is `max(T) - min(T) + 1` of the true interface.", "",
          "| case | protein | predicted | \\|R\\| | segs | true interval | T residues | span(T) "
          "| recall | \\|R\\|/span(T) | class |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for m in sorted(data["misses"], key=lambda r: (r["class"], r["case"], r["uniprot"])):
        flag = "" if m["recall"] >= RECALL_MIN else " ⚠"
        ratio = "n/a" if m["span_ratio"] is None else f"{m['span_ratio']:.2f}"
        over = " ⚠" if m["span_ratio"] and m["span_ratio"] > MAX_SPAN_RATIO else ""
        L.append(f"| {m['case']} r{m['run']} | {m['protein']} (`{m['uniprot']}`) | "
                 f"{m['predicted']} | {m['predicted_length']} | {m['predicted_segments']} | "
                 f"{m['true_interval']} | {m['true_residues']} | {m['true_span']} | "
                 f"{m['recall']:.3f}{flag} | {ratio}{over} | `{m['class']}` |")
    L += ["", "## The specific reason, per miss", ""]
    for m in sorted(data["misses"], key=lambda r: (r["class"], r["case"], r["uniprot"])):
        L.append(f"- **{m['case']} run {m['run']}, {m['protein']} (`{m['uniprot']}`)** — "
                 f"`{m['class']}`: {m['reason']}")
    origins = Counter(m["feature_origin"].get("verdict", "?") for m in data["misses"])
    L += ["", "## Where the submitted interval came from", "",
          "Each missed interval is checked against the live UniProt feature table for that "
          "accession — the same table `get_expected_interface_region` hands the agent, labelled "
          "\"annotations, NOT a known interface\". A match means the agent submitted the "
          "annotation instead of predicting the contact surface.", "",
          "| what the interval is | misses |", "|---|---|"]
    for verdict, n in origins.most_common():
        L.append(f"| {verdict} | {n} |")
    L += [""]
    for m in sorted(data["misses"], key=lambda r: (r["class"], r["case"])):
        fo = m["feature_origin"]
        if fo.get("features"):
            L.append(f"- **{m['case']} r{m['run']}, {m['protein']}** predicted "
                     f"`{m['predicted']}` — {fo['verdict']}: " +
                     "; ".join(f"`{f}`" for f in fo["features"]))
    L += ["", "## Per case", "", "| case | " + " | ".join(
        f"`{c}`" for c in ("span_exceeded", "range_shift", "no_evidence", "parse_failure",
                           "none")) + " |",
        "|---|---|---|---|---|---|"]
    for cid, counts in sorted(data["by_case"].items()):
        L.append(f"| {cid} | " + " | ".join(
            str(counts.get(c, 0)) for c in ("span_exceeded", "range_shift", "no_evidence",
                                            "parse_failure", "none")) + " |")
    L += ["", f"Reproduce: `python scripts/run_failure_analysis_v2.py --arm {data['arm']}`", "",
          APPEND_MARKER, ""]
    return "\n".join(L)


# Everything the script generates sits above this line; hand-written analysis is appended
# below it and preserved across regenerations, the same pattern the GENERATED blocks use.
APPEND_MARKER = "<!-- GENERATED ABOVE THIS LINE; hand-written analysis below is preserved -->"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--arm", default="agent")
    ap.add_argument("--benchmark", default="results/benchmark.json")
    ap.add_argument("--out", default="results")
    ap.add_argument("--offline", action="store_true",
                    help="skip the UniProt feature lookup (no network)")
    args = ap.parse_args(argv)

    path = ROOT / args.benchmark
    if not path.exists():
        print(f"{args.benchmark} not found - run scripts/run_benchmark.py first")
        return 1
    data = analyse(json.loads(path.read_text(encoding="utf-8")), args.arm, args.offline)
    out = ROOT / args.out
    suffix = "" if args.arm == "agent" else f"_{args.arm}"
    (out / f"failure_analysis_v2{suffix}.json").write_text(
        json.dumps(data, indent=2) + "\n", encoding="utf-8")
    md_path = out / f"failure_analysis_v2{suffix}.md"
    tail = ""
    if md_path.exists():
        existing = md_path.read_text(encoding="utf-8")
        if APPEND_MARKER in existing:
            tail = existing.split(APPEND_MARKER, 1)[1].lstrip("\n")
    md_path.write_text(render(data) + tail, encoding="utf-8")
    miss = data["verdicts_total"] - data["counts"].get("none", 0)
    print(f"{data['verdicts_total']} verdicts, {miss} missed: "
          + ", ".join(f"{c}={data['counts'].get(c, 0)}"
                      for c in ("span_exceeded", "range_shift", "no_evidence",
                                "parse_failure")))
    print(f"wrote results/failure_analysis_v2{suffix}.json and .md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
