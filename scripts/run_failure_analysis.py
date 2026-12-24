"""Attribute every protein-level benchmark verdict to a cause.

    python scripts/run_failure_analysis.py [--arm agent] [--out results]

Reads results/benchmark.json and writes results/failure_analysis.{json,md}. This is
analysis only: it adds no behaviour and changes no score. Every number comes from
benchmark.json; the classes below are decided by the recorded recall, predicted length
and true span, using the thresholds in agent/scoring.py.

Classes, applied in this order (the first that matches wins):

  parse_failure  the run did not yield a readable submission: it errored, submitted no
                 predicted_regions at all (None, or not a list), or submitted an entry
                 naming this accession that the scorer could not read (predicted length 0).
                 It is also the safety net for a miss these rules cannot otherwise explain.
  no_evidence    a readable submission that contains no region for this protein - including
                 an empty list - so the agent offered nothing for it.
  span_exceeded  the predicted region is longer than MAX_SPAN_RATIO x the true interface
                 span, so the span guard rejects it however good the recall is.
  range_shift    the predicted region is within the span limit but recall is below
                 RECALL_MIN: the right neighbourhood, offset or too narrow.
  none           a hit; no failure to attribute.

`none` is listed because all verdicts are attributed, not only the failures. The four
failure classes sum to the number of misses; adding `none` accounts for all of them.
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent.scoring import MAX_SPAN_RATIO, RECALL_MIN  # noqa: E402

FAILURE_CLASSES = ("range_shift", "span_exceeded", "no_evidence", "parse_failure")
CLASSES = FAILURE_CLASSES + ("none",)

DESCRIPTIONS = {
    "range_shift": f"within the span limit but recall < {RECALL_MIN}: right neighbourhood, "
                   f"offset or too narrow",
    "span_exceeded": f"predicted region longer than {MAX_SPAN_RATIO}x the true interface span, "
                     f"so the span guard rejects it whatever the recall",
    "no_evidence": "a well-formed submission containing no region for this protein",
    "parse_failure": "no readable submission: the run errored, submitted no predicted_regions "
                     "at all, or submitted an entry naming this protein that the scorer could not "
                     "read; also the safety net for a miss these rules cannot otherwise explain",
    "none": "a hit - no failure to attribute",
}


def _mentions(regions, accession: str) -> bool:
    for r in regions or []:
        if isinstance(r, dict) and r.get("uniprot") == accession:
            return True
    return False


def classify(run: dict, accession: str, per_protein: dict) -> str:
    """The cause of one protein-level verdict. See the module docstring for the order."""
    if per_protein.get("hit"):
        return "none"
    regions = run.get("predicted_regions")
    if run.get("error") or not isinstance(regions, list):
        return "parse_failure"
    predicted_length = per_protein.get("predicted_length", 0)
    if predicted_length == 0:
        # an entry exists for this accession but produced no residues -> unreadable
        return "parse_failure" if _mentions(regions, accession) else "no_evidence"
    if predicted_length > MAX_SPAN_RATIO * per_protein["true_span"]:
        return "span_exceeded"
    if per_protein.get("recall", 0.0) < RECALL_MIN:
        return "range_shift"
    # Not a hit, yet recall and span both pass. scoring.score_protein cannot produce this
    # (hit is true exactly when those two hold and R is non-empty), so reaching here means the
    # recorded verdict and the recorded numbers disagree. Counted, never silently dropped.
    return "parse_failure"


def analyse(data: dict, arm: str = "agent") -> dict:
    verdicts = []
    for case in data.get("cases", []):
        for run in case.get(arm, {}).get("runs", []) or []:
            for accession, p in (run.get("per_protein") or {}).items():
                verdicts.append({
                    "case": case["id"], "uniprot": accession, "run": run.get("run"),
                    "hit": bool(p.get("hit")),
                    "recall": p.get("recall"), "predicted_length": p.get("predicted_length"),
                    "true_span": p.get("true_span"),
                    "span_limit": MAX_SPAN_RATIO * p["true_span"] if p.get("true_span") else None,
                    "error": run.get("error"),
                    "class": classify(run, accession, p),
                })
    counts = {c: sum(1 for v in verdicts if v["class"] == c) for c in CLASSES}
    failures = sum(counts[c] for c in FAILURE_CLASSES)
    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": "results/benchmark.json", "arm": arm,
        "benchmark_generated_at": data.get("generated_at"), "model": data.get("model"),
        "runs_per_case": data.get("runs_per_case"),
        "thresholds": {"recall_min": RECALL_MIN, "max_span_ratio": MAX_SPAN_RATIO},
        "total_verdicts": len(verdicts), "n_failures": failures, "n_hits": counts["none"],
        "counts": counts, "verdicts": verdicts,
    }


def _example_rows(verdicts, cls, limit=2):
    rows = []
    for v in verdicts:
        if v["class"] != cls:
            continue
        rows.append(f"| `{v['case']}` | `{v['uniprot']}` | {v['run']} | "
                    f"{'n/a' if v['recall'] is None else format(v['recall'], '.3f')} | "
                    f"{v['predicted_length']} | {v['true_span']} | "
                    f"{'n/a' if v['span_limit'] is None else format(v['span_limit'], '.0f')} |")
        if len(rows) >= limit:
            break
    return rows


def render_markdown(a: dict) -> str:
    L = ["# Benchmark failure analysis", "",
         f"Generated by `python scripts/run_failure_analysis.py` at {a['generated_at']} from "
         f"`{a['source']}` (benchmark run {a['benchmark_generated_at']}, model "
         f"`{a['model']}`, {a['runs_per_case']} runs per case). Arm: `{a['arm']}`. "
         f"Every number is read from that file.", "",
         f"Thresholds from `agent/scoring.py`: `RECALL_MIN = {a['thresholds']['recall_min']}`, "
         f"`MAX_SPAN_RATIO = {a['thresholds']['max_span_ratio']}`. Neither is changed here.", "",
         "## Counts", "",
         f"**{a['total_verdicts']} protein-level verdicts** "
         f"({a['runs_per_case']} runs x 5 pairs x 2 proteins).", "",
         "| Class | Count | What it means |", "| --- | --- | --- |"]
    for c in CLASSES:
        L.append(f"| `{c}` | {a['counts'][c]} | {DESCRIPTIONS[c]} |")
    L += ["", f"The four failure classes sum to **{a['n_failures']}**, which is the number of "
              f"misses. Adding the {a['n_hits']} hits (`none`) accounts for all "
              f"{a['total_verdicts']} verdicts.", ""]

    L += ["## Two examples per class", ""]
    for c in CLASSES:
        L += [f"### `{c}` ({a['counts'][c]})", ""]
        rows = _example_rows(a["verdicts"], c)
        if not rows:
            L += ["None in this run.", ""]
            continue
        L += ["| Case | Protein | Run | Recall | Predicted length | True span | Span limit |",
              "| --- | --- | --- | --- | --- | --- | --- |"] + rows + [""]
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--arm", default="agent", choices=["agent", "baseline"])
    ap.add_argument("--out", default="results")
    ap.add_argument("--benchmark", default=None)
    args = ap.parse_args(argv)

    path = Path(args.benchmark) if args.benchmark else Path(args.out) / "benchmark.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    a = analyse(data, args.arm)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "failure_analysis.json").write_text(json.dumps(a, indent=2, ensure_ascii=False) + "\n",
                                               encoding="utf-8")
    (out / "failure_analysis.md").write_text(render_markdown(a) + "\n", encoding="utf-8")
    print(f"{a['total_verdicts']} verdicts: " +
          ", ".join(f"{c}={a['counts'][c]}" for c in CLASSES))
    print(f"wrote {out}/failure_analysis.json and failure_analysis.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
