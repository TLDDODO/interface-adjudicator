"""Measure what T5's bounded concurrency and on-disk cache do to the benchmark's wall clock.

    DEEPSEEK_API_KEY=... python scripts/measure_concurrency.py [--runs 1] [--concurrency 1,4]

Runs the same benchmark cases at each concurrency with a COLD cache (a fresh sqlite file,
so neither setting is helped by the other's stored bodies), then once more at the highest
concurrency with the cache left WARM. Writes results/concurrency.json.

These are timing runs. They are scored like any run but they are logged to their own file,
not results/runs.jsonl, so the committed workload and benchmark artefacts keep describing
the scored run. No number here is typed by hand.
"""
import argparse
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import os  # noqa: E402

from agent import benchmark, httpcache  # noqa: E402
from agent.llm_client import MODEL  # noqa: E402


def _one_setting(cases, runs, concurrency, cache_dir, log_path, model, max_steps) -> dict:
    os.environ["HTTP_CACHE_PATH"] = str(cache_dir)
    httpcache.close()
    httpcache.reset_stats()
    data = benchmark.run_benchmark(cases, runs, dry_run=False, model=model,
                                   max_steps=max_steps, log_path=log_path,
                                   concurrency=concurrency)
    return {"concurrency": data["concurrency"],
            "wall_clock_total_s": data["wall_clock_total_s"],
            "mean_score_agent": data["overall"]["agent"]["mean_score"],
            "median_latency_s": data["overall"]["agent"]["median_latency_s"],
            "n_errors": data["overall"]["agent"]["n_errors"],
            "http_cache": {k: data["http_cache"][k]
                           for k in ("hits", "misses", "lookups", "hit_rate", "stores")}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", type=int, default=1, help="runs per case and arm (timing needs few)")
    ap.add_argument("--concurrency", default="1,4")
    ap.add_argument("--cases", default="benchmark/")
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--max-steps", type=int, default=12)
    ap.add_argument("--out", default="results")
    args = ap.parse_args(argv)

    if not os.environ.get("DEEPSEEK_API_KEY"):
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "concurrency.json").write_text(json.dumps(
            {"status": "BLOCKED", "reason": "DEEPSEEK_API_KEY is not set; no timing run was made"},
            indent=2) + "\n", encoding="utf-8")
        print("BLOCKED: DEEPSEEK_API_KEY is not set")
        return 0

    levels = [int(x) for x in args.concurrency.split(",") if x.strip()]
    cases = benchmark.load_cases(args.cases)
    saved_cache = os.environ.get("HTTP_CACHE_PATH")
    settings = []
    with tempfile.TemporaryDirectory() as tmp:
        log_path = Path(tmp) / "timing_runs.jsonl"
        for level in levels:
            cold = Path(tmp) / f"cache_c{level}.sqlite"
            s = _one_setting(cases, args.runs, level, cold, log_path, args.model, args.max_steps)
            s["cache"] = "cold"
            settings.append(s)
            print(f"concurrency {level}, cold cache: {s['wall_clock_total_s']}s")
        warm_level = max(levels)
        warm = Path(tmp) / f"cache_c{warm_level}.sqlite"      # reuse the one just filled
        s = _one_setting(cases, args.runs, warm_level, warm, log_path, args.model, args.max_steps)
        s["cache"] = "warm"
        settings.append(s)
        print(f"concurrency {warm_level}, warm cache: {s['wall_clock_total_s']}s "
              f"(cache hit rate {s['http_cache']['hit_rate']})")

    httpcache.close()
    if saved_cache is None:
        os.environ.pop("HTTP_CACHE_PATH", None)
    else:
        os.environ["HTTP_CACHE_PATH"] = saved_cache

    cold = {s["concurrency"]: s for s in settings if s["cache"] == "cold"}
    base, best = cold.get(min(levels)), cold.get(max(levels))
    warm_s = next(s for s in settings if s["cache"] == "warm")
    data = {
        "status": "ok",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "model": args.model, "runs_per_case": args.runs, "n_cases": len(cases),
        "settings": settings,
        "sequential_wall_clock_s": base["wall_clock_total_s"] if base else None,
        "concurrent_wall_clock_s": best["wall_clock_total_s"] if best else None,
        "speedup_from_concurrency": (round(base["wall_clock_total_s"] / best["wall_clock_total_s"], 2)
                                     if base and best and best["wall_clock_total_s"] else None),
        "warm_cache_wall_clock_s": warm_s["wall_clock_total_s"],
        "speedup_from_warm_cache": (round(best["wall_clock_total_s"] / warm_s["wall_clock_total_s"], 2)
                                    if best and warm_s["wall_clock_total_s"] else None),
        "note": "Timing runs, logged separately from results/runs.jsonl. Wall clock covers the "
                "whole benchmark (every case and both arms), not one query. The agent's score is "
                "reported alongside so a speed gain that broke the runs would be visible.",
    }
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "concurrency.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                                          encoding="utf-8")
    print(f"wrote {out}/concurrency.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
