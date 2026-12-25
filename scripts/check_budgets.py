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
import math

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
    run_metrics = {"prompt_tokens": "max_prompt_tokens",
                   "completion_tokens": "max_completion_tokens",
                   "wall_clock_s": "max_wall_clock_s", "llm_calls": "max_llm_calls"}
    run_limits = budget_data.get("run", {})
    print(f"\n{'per run (exact, from the API usage field)':32s} {'observed':>14} {'budget':>8}")
    for metric, key in run_metrics.items():
        seen = [r[metric] for r in runs if r.get(metric) is not None]
        print(f"{metric:32s} {(round(max(seen), 2) if seen else '-'):>14} "
              f"{run_limits.get(key, '-'):>8}")
    print("\nSeconds are exact. Token figures are the result's character count divided by "
          f"{__import__('agent.runlog', fromlist=['x']).CHARS_PER_TOKEN}, rounded up - an "
          "approximation, because the provider's tokenizer is not available offline.")
    return 0


# Headroom for the per-run block. config/budgets.yaml has used ~1.5x the observed maximum
# for these since they were first set; the per-tool default is higher (2.5) because those
# figures are a char/4 estimate rather than the API's exact count.
RUN_FACTOR = 1.5


def suggest(runs, budget_data, factor: float) -> int:
    """Print a `tools:` block derived from the observed maxima, so budgets are calibrated by
    arithmetic on the log rather than transcribed by hand. The factor is the headroom, stated
    in the output and in config/budgets.yaml."""
    obs = B.observe(runs)
    if not obs:
        print("No per-call records in the run log yet; nothing to suggest from.")
        return 0
    print(f"# Suggested budgets: observed maximum x {factor:g}, rounded up, with a floor of "
          f"2 s / 300 approx tokens. Never below the current budget - see the comment in "
          f"scripts/check_budgets.py:suggest.")
    print(f"# From {sum(o.calls for o in obs.values())} recorded calls in "
          f"{len(runs)} run(s). Regenerate with: "
          f"python scripts/check_budgets.py --suggest --factor {factor:g}")
    print("tools:")
    for name, o in sorted(obs.items()):
        secs = max(2.0, math.ceil((o.max_seconds or 0.0) * factor * 10) / 10)
        toks = max(300, int(math.ceil((o.max_approx_out_tokens or 0) * factor / 100) * 100))
        keep = B.budget_for(budget_data, name)
        # Never propose lowering a budget that was set deliberately higher than the observed
        # maximum. A network tool's budget covers the retry ladder, which this log may not
        # contain, and a log is always a sample: tightening on it would turn a budget into a
        # tripwire for traffic that simply has not been seen yet. Tightening stays a
        # deliberate act - pass a smaller --factor to see what a tighter calibration implies.
        secs = max(secs, float(keep.get("max_seconds") or 0.0))
        toks = max(toks, int(keep.get("max_approx_out_tokens") or 0))
        print(f"  {name + ':':32s} {{max_seconds: {secs:g}, max_approx_out_tokens: {toks}}}")

    # The per-run block, by the same arithmetic. It was missing, so the one budget this
    # script could not calibrate was the per-run one - and that is where a change to the
    # loop (an extra submission round, a debate) actually shows up. RUN_FACTOR is the
    # headroom config/budgets.yaml has always used for this block, kept separate from the
    # per-tool factor because these are exact counts from the API, not a char/4 estimate.
    print(f"\n# Per run, observed maximum x {RUN_FACTOR:g}, rounded up. Median is printed "
          f"beside each so the spread is visible: a budget set off a maximum that is many "
          f"times the median is covering one outlier, not normal traffic.")
    print("run:")
    for metric, key, rounding in (("prompt_tokens", "max_prompt_tokens", 10000),
                                  ("completion_tokens", "max_completion_tokens", 1000),
                                  ("wall_clock_s", "max_wall_clock_s", 10),
                                  ("llm_calls", "max_llm_calls", 1)):
        seen = sorted(r[metric] for r in runs if r.get(metric) is not None)
        if not seen:
            continue
        hi, mid = seen[-1], seen[len(seen) // 2]
        want = math.ceil(hi * RUN_FACTOR / rounding) * rounding
        want = max(want, budget_data.get("run", {}).get(key, 0))
        shown = f"{want:g}" if isinstance(want, float) else want
        print(f"  {key + ':':24s} {shown:<10} # observed max {hi:g}, median {mid:g}, "
              f"over {len(seen)} run(s)")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--budgets", type=Path, default=B.BUDGET_PATH)
    ap.add_argument("--runs", type=Path, default=B.LOG_PATH)
    ap.add_argument("--out", type=Path, default=ROOT / "results" / "budgets.json")
    ap.add_argument("--strict", action="store_true",
                    help="fail if a tool that was called has no budget entry")
    ap.add_argument("--suggest", action="store_true",
                    help="print a tools: block calibrated from the observed maxima, and exit 0")
    ap.add_argument("--factor", type=float, default=2.5,
                    help="headroom over the observed maximum for --suggest (default 2.5)")
    ap.add_argument("--show-observed", action="store_true",
                    help="print what the log shows next to each budget, and exit 0")
    args = ap.parse_args(argv)

    budget_data = B.load(args.budgets)
    runs = B.read_runs(args.runs)
    if args.show_observed:
        return show_observed(runs, budget_data)
    if args.suggest:
        return suggest(runs, budget_data, args.factor)

    report = B.check(runs, budget_data, strict=args.strict)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(f"{report['runs_checked']} run(s), {report['tool_calls_checked']} recorded tool "
          f"call(s) checked against {args.budgets.name}")
    if report["tools_without_a_budget"]:
        print("no budget entry for: " + ", ".join(report["tools_without_a_budget"]))
    if report["fixed_breaches"]:
        # Printed on a pass as well as a failure: a waived breach that nobody sees is a
        # hidden one.
        print(f"{len(report['fixed_breaches'])} breach(es) from before "
              f"{report['enforced_from']}, already fixed (see config/budgets.yaml):")
        for v in report["fixed_breaches"]:
            print("  " + B.Violation(**v).line())
    if report["status"] == "ok":
        print("within budget")
        return 0
    print(f"OVER BUDGET ({len(report['violations'])}):")
    for v in report["violations"]:
        print("  " + B.Violation(**v).line())
    return 1


if __name__ == "__main__":
    sys.exit(main())
