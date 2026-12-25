"""Compare the current benchmark.json with the version committed before a given change.

The "before" numbers are read out of git, not typed in, so a before/after claim in README
cannot drift from what was actually measured.

    python scripts/compare_benchmark_runs.py                 # writes results/benchmark_change.json
    python scripts/compare_benchmark_runs.py --before <sha>

`--before` defaults to the commit that last changed results/benchmark.json BEFORE the current
one, found with `git log -- results/benchmark.json`, so it is the previous recorded run
whatever that was. Pass a sha to compare against a specific one.
"""
from __future__ import annotations
import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIELDS = ("mean_score", "protein_hits", "protein_total", "mean_cost_usd",
          "median_latency_s", "stability", "n_runs", "n_errors")


def _git(*args: str) -> str:
    return subprocess.run(("git", *args), cwd=ROOT, check=True,
                          capture_output=True, text=True).stdout


def previous_commit(path: str = "results/benchmark.json") -> str:
    """The commit before the newest one that touched `path`."""
    shas = _git("log", "--format=%H", "--", path).split()
    if len(shas) < 2:
        raise SystemExit(f"{path} has fewer than two recorded versions")
    return shas[1]


def _side(d: dict, who: str) -> dict:
    s = (d.get("overall") or {}).get(who) or {}
    return {k: s.get(k) for k in FIELDS}


def compare(before: dict, after: dict, before_sha: str) -> dict:
    out = {"before_commit": before_sha,
           "before_generated_at": before.get("generated_at"),
           "after_generated_at": after.get("generated_at"),
           "runs_per_case": after.get("runs_per_case"), "sides": {}}
    for who in ("agent", "baseline"):
        b, a = _side(before, who), _side(after, who)
        row = {"before": b, "after": a, "delta": {}, "pct": {}}
        for k in ("mean_score", "mean_cost_usd", "median_latency_s"):
            if isinstance(b.get(k), (int, float)) and isinstance(a.get(k), (int, float)):
                row["delta"][k] = round(a[k] - b[k], 6)
                row["pct"][k] = round(100 * (a[k] - b[k]) / b[k], 1) if b[k] else None
        out["sides"][who] = row
    return out


def render(d: dict) -> str:
    L = [f"Before: commit `{d['before_commit'][:7]}` ({d['before_generated_at']})",
         f"After:  {d['after_generated_at']}", ""]
    for who, row in d["sides"].items():
        b, a, p = row["before"], row["after"], row["pct"]
        L.append(f"{who}: score {b['mean_score']:.4f} -> {a['mean_score']:.4f}"
                 f" | hits {b['protein_hits']}/{b['protein_total']}"
                 f" -> {a['protein_hits']}/{a['protein_total']}"
                 f" | cost ${b['mean_cost_usd']:.5f} -> ${a['mean_cost_usd']:.5f}"
                 f" ({p.get('mean_cost_usd'):+.1f}%)"
                 f" | latency {b['median_latency_s']:.2f}s -> {a['median_latency_s']:.2f}s"
                 f" ({p.get('median_latency_s'):+.1f}%)")
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--before", default=None, help="sha to compare against (default: previous)")
    ap.add_argument("--path", default="results/benchmark.json")
    ap.add_argument("--out", default="results/benchmark_change.json")
    args = ap.parse_args(argv)
    sha = args.before or previous_commit(args.path)
    before = json.loads(_git("show", f"{sha}:{args.path}"))
    after = json.loads((ROOT / args.path).read_text(encoding="utf-8"))
    d = compare(before, after, sha)
    (ROOT / args.out).write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
    print(render(d))
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
