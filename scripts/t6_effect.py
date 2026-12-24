"""Tabulate what the partner-interface evidence source (T6) did to the benchmark score.

    python scripts/t6_effect.py            # writes results/t6_effect.json
    python scripts/t6_effect.py --check    # fails if the committed JSON is out of date

Reads the three live benchmark runs kept in results/t6_runs/ and reports them side by side.
Nothing here is typed by hand: every number is read out of those run files, which are the
unedited output of `python scripts/run_benchmark.py --runs 3`.

The three runs, in order:
  1_before_partner_interfaces  - the agent without get_partner_interfaces
  2_with_partner_interfaces    - with it; one run of this benchmark died on a malformed
                                 tool call, which counted as a miss
  3_after_dispatch_fix         - with it, after agent/run_agent.py started handing a
                                 wrongly-argued tool call back to the model
Two changes therefore sit between run 1 and run 3, and both are reported.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNS_DIR = ROOT / "results" / "t6_runs"
OUT = ROOT / "results" / "t6_effect.json"

LABELS = {
    "1_before_partner_interfaces": "before `get_partner_interfaces`",
    "2_with_partner_interfaces": "with `get_partner_interfaces`",
    "3_after_dispatch_fix": "after the malformed-tool-call fix",
}


def _row(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    o = data["overall"]
    return {
        "run": path.stem, "label": LABELS.get(path.stem, path.stem),
        "generated_at": data.get("generated_at"), "model": data.get("model"),
        "runs_per_case": data.get("runs_per_case"), "n_cases": len(data.get("cases", [])),
        "agent": {k: o["agent"].get(k) for k in
                  ("mean_score", "protein_hits", "protein_total", "stability", "n_errors",
                   "median_latency_s", "mean_cost_usd")},
        "baseline": {k: o["baseline"].get(k) for k in
                     ("mean_score", "protein_hits", "stability", "n_errors")},
        "per_case_agent": {c["id"]: c["agent"]["mean_score"] for c in data.get("cases", [])},
    }


def analyse() -> dict:
    paths = sorted(RUNS_DIR.glob("*.json"))
    if not paths:
        return {"status": "BLOCKED", "reason": f"no run files in {RUNS_DIR}"}
    rows = [_row(p) for p in paths]
    first, last = rows[0], rows[-1]
    moved = {cid: [first["per_case_agent"].get(cid), last["per_case_agent"].get(cid)]
             for cid in last["per_case_agent"]}
    return {
        "status": "ok",
        "runs": rows,
        "agent_score_change": round(last["agent"]["mean_score"] - first["agent"]["mean_score"], 4),
        "baseline_score_change": round(last["baseline"]["mean_score"] - first["baseline"]["mean_score"], 4),
        "agent_hits_change": last["agent"]["protein_hits"] - first["agent"]["protein_hits"],
        "cases_that_moved": {k: v for k, v in moved.items() if v[0] != v[1]},
        "note": "The baseline arm's own change is the run-to-run variance of the model's "
                "answers at this sample size: nothing in its path was altered between these "
                "runs. Read the agent's change against it, not against zero.",
    }


def render(data: dict) -> str:
    if data.get("status") != "ok":
        return f"_No comparison available ({data.get('reason')})._"
    r0, rl = data["runs"][0], data["runs"][-1]
    L = [f"Three live benchmark runs, model `{rl['model']}`, {rl['n_cases']} pairs x "
         f"{rl['runs_per_case']} runs, same scoring rule "
         "(`python scripts/run_benchmark.py --runs 3`; the run files are in "
         "[`results/t6_runs/`](results/t6_runs/)).", "",
         "| run | agent | no-tool baseline | agent protein hits | agent runs that errored |",
         "|---|---|---|---|---|"]
    for row in data["runs"]:
        L.append(f"| {row['label']} | {row['agent']['mean_score']:.3f} | "
                 f"{row['baseline']['mean_score']:.3f} | "
                 f"{row['agent']['protein_hits']}/{row['agent']['protein_total']} | "
                 f"{row['agent']['n_errors']} |")
    moved = ", ".join(f"`{k}` {v[0]:.3f} -> {v[1]:.3f}" for k, v in data["cases_that_moved"].items())
    L += ["",
          f"The agent moved **{data['agent_score_change']:+.3f}** "
          f"({r0['agent']['mean_score']:.3f} -> {rl['agent']['mean_score']:.3f}) and the "
          f"no-tool baseline **{data['baseline_score_change']:+.3f}** "
          f"({r0['baseline']['mean_score']:.3f} -> {rl['baseline']['mean_score']:.3f}). "
          "Nothing in the baseline's path was changed between these runs, so its movement is "
          "the run-to-run variance of the model's own answers at this sample size. Read the "
          "agent's change against that, not against zero.",
          "",
          "Two changes sit between the first run and the last and both are reported rather "
          "than one credited: the new evidence source, and a fix that stops a wrongly-argued "
          "tool call from ending a run (`agent/run_agent.py` now hands the error back to the "
          "model). Cases that moved: " + (moved or "none") + "."]
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="exit 1 if the committed JSON differs")
    args = ap.parse_args(argv)
    data = analyse()
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    if args.check:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if current != text:
            print(f"{OUT} is out of date; run python scripts/t6_effect.py")
            return 1
        print("up to date")
        return 0
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT}")
    print(f"agent {data['agent_score_change']:+.3f}, baseline {data['baseline_score_change']:+.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
