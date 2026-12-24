"""T9 - fail the build when a tool or a run goes over its budget.

    python scripts/check_budgets.py                  # check the committed run log
    python scripts/check_budgets.py --show-observed  # what the log shows, next to each budget
    python scripts/check_budgets.py --strict         # also fail on a tool with no budget entry
    python scripts/check_budgets.py --budgets F --runs G   # check other files (used by tests)

Exit code 0 when everything is within budget, 1 when something is over, so CI can run it
directly. Writes results/budgets.json. Reads only what the agent recorded; it measures
nothing itself and estimates nothing.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent import budgets as B  # noqa: E402


def show_observed(runs, budget_data) -> int:
    obs = B.observe(runs)
    if not obs:
        print("No per-call records in the run log yet (per-call timing is recent). "
              "Run the agent once, then try again.")
        return 0
    print(f"{'tool':32s} {'calls':>5} {'max s':>8} {'budget':>8} {'max tok':>8} {'budget':>8}")
    for name, o in sorted(obs.items()):
        limits = B.budget_for(budget_data, name)
        print(f"{name:32s} {o.calls:5d} "
              f"{(round(o.max_seconds, 2) if o.max_seconds is not None else '-'):>8} "
              f"{limits.get('max_seconds', '-'):>8} "
              f"{(o.max_approx_out_tokens if o.max_approx_out_tokens is not None else '-'):>8} "
              f"{limits.get('max_approx_out_tokens', '-'):>8}")
    print("\nSeconds are exact. Token figures are the result's character count divided by "
          f"{__import__('agent.runlog', fromlist=['x']).CHARS_PER_TOKEN}, rounded up - an "
          "approximation, because the provider's tokenizer is not available offline.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--budgets", type=Path, default=B.BUDGET_PATH)
    ap.add_argument("--runs", type=Path, default=B.LOG_PATH)
    ap.add_argument("--out", type=Path, default=ROOT / "results" / "budgets.json")
    ap.add_argument("--strict", action="store_true",
                    help="fail if a tool that was called has no budget entry")
    ap.add_argument("--show-observed", action="store_true",
                    help="print what the log shows next to each budget, and exit 0")
    args = ap.parse_args(argv)

    budget_data = B.load(args.budgets)
    runs = B.read_runs(args.runs)
    if args.show_observed:
        return show_observed(runs, budget_data)

    report = B.check(runs, budget_data, strict=args.strict)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(f"{report['runs_checked']} run(s), {report['tool_calls_checked']} recorded tool "
          f"call(s) checked against {args.budgets.name}")
    if report["tools_without_a_budget"]:
        print("no budget entry for: " + ", ".join(report["tools_without_a_budget"]))
    if report["status"] == "ok":
        print("within budget")
        return 0
    print(f"OVER BUDGET ({len(report['violations'])}):")
    for v in report["violations"]:
        print("  " + B.Violation(**v).line())
    return 1


if __name__ == "__main__":
    sys.exit(main())
