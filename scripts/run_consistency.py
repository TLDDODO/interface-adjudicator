"""T10 - does sampling a case N times and keeping the majority consensus score better?

    DEEPSEEK_API_KEY=... python scripts/run_consistency.py --n 5
    python scripts/run_consistency.py --n 3 --dry-run        # fake client, no API calls

Writes results/consistency.{json,md}: per case, the score of the first sample alone (N=1)
against the score of the majority consensus of all N, with the cost and wall clock of each.
Scoring is agent/scoring.py, unchanged - the consensus is scored exactly like a single answer.

If N=5 does not beat N=1 the step says to delete agent/consistency.py and record that it was
tried; this script is what decides that, and the answer goes in README either way.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent import benchmark, cases as cases_mod, consistency, runlog, scoring  # noqa: E402
from agent.llm_client import MODEL  # noqa: E402


def _sum(values):
    present = [v for v in values if v is not None]
    return round(sum(present), 6) if present else None


def run_case(case, n: int, dry_run: bool, model: str, max_steps: int) -> dict:
    truth = case.ground_truth["interface_residues"]
    samples = []
    with tempfile.TemporaryDirectory() as tmp:
        for i in range(n):
            log = Path(tmp) / f"run{i}.jsonl"
            # The recorder has to be pointed at this sample's own file, the way
            # agent/benchmark.py does it; without this the run is written to the shared log,
            # `_one` reads an empty file, and every latency and cost comes back None.
            token = runlog.LOG_PATH.set(str(log))
            try:
                samples.append(benchmark._one("agent", case, model, max_steps, log, dry_run))
            finally:
                runlog.LOG_PATH.reset(token)

    first = samples[0]
    consensus = consistency.consensus_regions([s["predicted_regions"] for s in samples])
    cons_score = scoring.score_case(consensus, truth)
    return {
        "case": case.id,
        "n": n,
        "n1": {"score": first["score"], "per_protein": first["per_protein"],
               "cost_usd": first["cost_usd"], "latency_s": first["latency_s"],
               "error": first["error"]},
        "nN": {"score": cons_score["score"], "per_protein": cons_score["per_protein"],
               "cost_usd": _sum(s["cost_usd"] for s in samples),
               "latency_s": _sum(s["latency_s"] for s in samples),
               "errors": [s["error"] for s in samples if s["error"]]},
        "sample_scores": [s["score"] for s in samples],
        "consensus_regions": consensus,
        "agreement": consistency.agreement([s["predicted_regions"] for s in samples]),
    }


def _mean(values):
    present = [v for v in values if v is not None]
    return round(statistics.mean(present), 4) if present else None


def render(data: dict) -> str:
    if data.get("status") != "ok":
        return f"# Self-consistency sampling (T10)\n\nNo measurement: {data.get('reason')}\n"
    o = data["overall"]
    L = ["# Self-consistency sampling (T10)", "",
         f"`python scripts/run_consistency.py --n {data['n']}` at {data['generated_at']}, model "
         f"`{data['model']}`{' (DRY RUN - fake client, not a real measurement)' if data['dry_run'] else ''}. "
         "Each case is sampled N times; the majority consensus interval per protein is scored "
         "with the same rule as a single answer (`agent/scoring.py`, unchanged: recall ≥ "
         f"{scoring.RECALL_MIN:.0%}, predicted length ≤ {scoring.MAX_SPAN_RATIO:g}× the true span).",
         "", f"| case | N=1 | N={data['n']} consensus | N=1 cost | N={data['n']} cost | sample scores |",
         "|---|---|---|---|---|---|"]
    for c in data["cases"]:
        fmt = lambda v: "n/a" if v is None else f"{v:.3f}"
        money = lambda v: "n/a" if v is None else f"${v:.4f}"
        L.append(f"| {c['case']} | {fmt(c['n1']['score'])} | {fmt(c['nN']['score'])} | "
                 f"{money(c['n1']['cost_usd'])} | {money(c['nN']['cost_usd'])} | "
                 f"{', '.join(fmt(s) for s in c['sample_scores'])} |")
    L.append(f"| **overall** | **{_fmt(o['n1_mean_score'])}** | **{_fmt(o['nN_mean_score'])}** | "
             f"**{_money(o['n1_total_cost_usd'])}** | **{_money(o['nN_total_cost_usd'])}** | |")
    L += ["", f"**Verdict: {o['verdict']}.** {o['verdict_detail']}", ""]
    return "\n".join(L) + "\n"


def _fmt(v):
    return "n/a" if v is None else f"{v:.3f}"


def _money(v):
    return "n/a" if v is None else f"${v:.4f}"


def verdict_for(n1, nN, n1_cost, nN_cost, n: int) -> tuple[str, str]:
    if n1 is None or nN is None:
        return "no result", "A score is missing, so the two cannot be compared."
    delta = nN - n1
    times = f"{nN_cost / n1_cost:.1f}x" if n1_cost and nN_cost else f"about {n}x"
    if delta > 0:
        return ("consensus scores higher",
                f"N={n} scores {delta:+.3f} above a single sample, for {times} the cost. "
                "Whether that is worth paying is a judgement about the use, not a fact this "
                "measurement settles; the cost is stated so it can be made.")
    if delta < 0:
        return ("consensus scores lower",
                f"N={n} scores {delta:.3f} BELOW a single sample while costing {times} as "
                "much. Taking the majority interval discards residues only some samples found, "
                "and on this benchmark that loses more than the agreement gains.")
    return ("no change",
            f"N={n} scores exactly the same as a single sample, for {times} the cost. "
            "Sampling bought nothing measurable here.")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--dry-run", action="store_true", help="fake client; proves the plumbing only")
    ap.add_argument("--max-steps", type=int, default=20)
    ap.add_argument("--out", type=Path, default=ROOT / "results")
    args = ap.parse_args(argv)

    if not args.dry_run and not os.environ.get("DEEPSEEK_API_KEY"):
        data = {"status": "BLOCKED", "reason": "no DEEPSEEK_API_KEY; live sampling not run"}
    else:
        t0 = time.monotonic()
        results = [run_case(c, args.n, args.dry_run, MODEL, args.max_steps)
                   for c in cases_mod.load_benchmark()]
        n1 = _mean([c["n1"]["score"] for c in results])
        nN = _mean([c["nN"]["score"] for c in results])
        n1_cost = _sum(c["n1"]["cost_usd"] for c in results)
        nN_cost = _sum(c["nN"]["cost_usd"] for c in results)
        verdict, detail = verdict_for(n1, nN, n1_cost, nN_cost, args.n)
        data = {
            "status": "ok", "dry_run": args.dry_run, "n": args.n, "model": MODEL,
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "wall_clock_total_s": round(time.monotonic() - t0, 1),
            "scoring": {"recall_min": scoring.RECALL_MIN,
                        "max_span_ratio": scoring.MAX_SPAN_RATIO},
            "cases": results,
            "overall": {"n1_mean_score": n1, "nN_mean_score": nN,
                        "n1_total_cost_usd": n1_cost, "nN_total_cost_usd": nN_cost,
                        "verdict": verdict, "verdict_detail": detail},
        }

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "consistency.json").write_text(json.dumps(data, indent=2) + "\n",
                                               encoding="utf-8")
    (args.out / "consistency.md").write_text(render(data), encoding="utf-8")
    print(f"wrote {args.out}/consistency.json and consistency.md")
    if data.get("status") == "ok":
        print(f"  N=1 {data['overall']['n1_mean_score']}  vs  N={args.n} "
              f"{data['overall']['nN_mean_score']}  ->  {data['overall']['verdict']}")
    else:
        print(f"  {data['status']}: {data['reason']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
