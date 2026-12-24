"""Fill the generated blocks of README.md and docs/business_case.md from results/*.json.

    python scripts/generate_docs.py           # rewrite the blocks
    python scripts/generate_docs.py --check   # exit 1 if either file is out of date

Only the text between `<!-- GENERATED:<name>:START -->` and `<!-- GENERATED:<name>:END -->`
is rewritten; every number in those blocks comes from results/benchmark.json (and its
error_injection section). Running the script twice gives no diff. Dry-run or BLOCKED
results are never turned into numbers.
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANUAL_NOTE = "Manual time was not measured"


def _load(root: Path) -> dict:
    try:
        return json.loads((root / "results" / "benchmark.json").read_text(encoding="utf-8"))
    except Exception:
        return {"status": "missing"}


def _live(data: dict) -> bool:
    return data.get("status") == "ok" and not data.get("dry_run")


def _f(x, fmt="{:.2f}"):
    return "n/a" if x is None else fmt.format(x)


def _cost(x):
    return "n/a" if x is None else f"${x:.4f}"


def _ei_line(data: dict) -> str:
    ei = data.get("error_injection") or {}
    if ei.get("status") != "ok":
        return "Error injection: no result yet."
    s = ei["summary"]
    return (f"Error injection (FAT10–MAD2): {s['caught']} of {s['injected']} injected errors caught "
            f"({s['intercept_rate']:.0%}); passed through {s['passed_through']}; inconclusive {s['inconclusive']}.")


# --- README block ---------------------------------------------------------------------
def readme_block(data: dict) -> str:
    if not _live(data):
        why = "dry run" if data.get("dry_run") else data.get("status")
        return (f"_No live benchmark results in `results/benchmark.json` ({why}); "
                "run `python scripts/run_benchmark.py` with `DEEPSEEK_API_KEY` set._")
    o = data["overall"]
    L = [f"Model `{data['model']}`, {data['runs_per_case']} run(s) per case and arm, generated "
         f"{data['generated_at']}. Score = mean of the two proteins' region hits "
         f"(recall ≥ {data['scoring']['recall_min']:.0%}, predicted length ≤ "
         f"{data['scoring']['max_span_ratio']:g}× the true span).", "",
         "| pair | truth PDB | agent | no-tool baseline |", "|---|---|---|---|"]
    for c in data["cases"]:
        L.append(f"| {c['pair']} | {c['ground_truth_pdb']} | {_f(c['agent']['mean_score'])} | "
                 f"{_f(c['baseline']['mean_score'])} |")
    L.append(f"| **overall** | | **{_f(o['agent']['mean_score'])}** | **{_f(o['baseline']['mean_score'])}** |")
    L += ["", _ei_line(data), "", _comparison_sentence(data), "",
          "Full table (stability, latency, cost): [`results/benchmark.md`](results/benchmark.md)."]
    return "\n".join(L)


# --- business case block --------------------------------------------------------------
def _wl_row(label, g):
    return (f"| {label} | {g['queries']} | {_f(g['mean_tool_calls'], '{:.1f}')} | "
            f"{_f(g['mean_databases'], '{:.1f}')} | {_f(g['mean_data_api_calls'], '{:.1f}')} | "
            f"{_f(g['mean_llm_calls'], '{:.1f}')} | {_f(g['mean_records_processed'], '{:.0f}')} | "
            f"{_f(g['median_wall_clock_s'], '{:.1f}')} s | {_cost(g['mean_cost_usd'])} |")


def business_block(data: dict) -> str:
    if not _live(data):
        why = "dry run" if data.get("dry_run") else data.get("status")
        return (f"_`results/benchmark.json` has no live run results ({why}), so no numbers are filled in here. "
                "Run `python scripts/run_benchmark.py` first._")
    w = data.get("workload") or {}
    if w.get("status") != "ok" or not w.get("groups"):
        return ("_No workload metrics yet. Run `python scripts/workload_metrics.py` "
                "(it reads `results/runs.jsonl`)._")
    names = {"benchmark_agent": "Investigator agent (with tools, benchmark cases)",
             "benchmark_baseline": "No-tool baseline (same model answering directly)",
             "other_agent": "Investigator agent (non-benchmark: web app / CLI use)",
             "other_debate": "Debate (no benchmark case recorded: web app / CLI use)"}
    comp = w.get("log_composition") or {}
    L = [f"Source: `results/runs.jsonl`, aggregated by `scripts/workload_metrics.py` (`results/workload.json`); "
         f"model `{data['model']}`, price list checked {data['pricing_last_checked']}; prices come from a "
         "third-party price list, see `config/pricing.yaml`. The figures are per-query means (time is the "
         "median), counted by the program at run time, not estimated.", "",
         "| flow | queries | tool calls | databases reached | data API calls | model calls | records processed | time | cost |",
         "|---|---|---|---|---|---|---|---|---|"]
    for key, g in w["groups"].items():
        L.append(_wl_row(names.get(key, key), g))
    L += ["", "Definitions:",
          "- **Data API calls**: requests our code sent to external data sources (PDBe, UniProt, PubMed), "
          "counted when sent, failed ones included; a PDBe MCP query counts as one.",
          "- **Databases reached**: the number of external databases reached successfully at least once "
          "(the local MD result file is not a database).",
          "- **Records processed**: records returned by or checked against the data sources (PDBe entries, "
          "PubMed abstracts, UniProt annotations, residues checked), plus the residue rows read from the "
          "local MD result file.",
          f"- {w['excluded_lines_without_activity']} run-log lines written before the counters existed have "
          "no such fields; they are excluded and were not back-filled by guessing.",
          (f"- Log composition: {w['log_lines']} lines in all, of which {comp['benchmark_case_lines']} carry a "
           f"benchmark case id (the log does not record which program wrote them); the other "
           f"{comp['non_benchmark_lines']} carry no benchmark case id and are treated as non-benchmark queries "
           "run through the web app or the CLI (the log does not tell them apart). They are listed separately "
           "and are in no benchmark score.") if comp else "",
          "", "**" + MANUAL_NOTE + ".** No manual baseline was ever measured, so this document estimates neither "
          "manual time nor manual cost and cannot say how much the agent saves; the table above only describes "
          "the workload of the automated flow itself.", "",
          f"Accuracy on the same cases: agent {_f(data['overall']['agent']['mean_score'])}, no-tool baseline "
          f"{_f(data['overall']['baseline']['mean_score'])} (scoring rule in `docs/benchmark_design.md`; the "
          "baseline measures what the agent adds over the model \"reciting the answer\").", "", _ei_line(data)]
    return "\n".join(L)


def _comparison_sentence(data: dict) -> str:
    """State the agent-vs-baseline outcome plainly, whichever way it went."""
    o = data["overall"]
    a, b = o["agent"]["mean_score"], o["baseline"]["mean_score"]
    if a is None or b is None:
        return "Agent and baseline cannot be compared: a score is missing."
    delta = a - b
    if delta > 0:
        lead = (f"**The agent scores {delta:+.3f} above the no-tool baseline** "
                f"({_f(a, '{:.3f}')} vs {_f(b, '{:.3f}')}).")
    elif delta < 0:
        lead = (f"**The no-tool baseline currently scores higher than the agent, by "
                f"{-delta:.3f}** ({_f(b, '{:.3f}')} vs {_f(a, '{:.3f}')}). On this benchmark and this "
                f"model the tools do not pay for themselves.")
    else:
        lead = f"**The agent and the no-tool baseline score the same** ({_f(a, '{:.3f}')})."
    return (lead + " Read neither number as interface accuracy on its own: a prediction counts as a "
            f"hit when it is no longer than {data['scoring']['max_span_ratio']:g}x the true interface "
            "*span*, so for a spread-out interface that limit can exceed the whole protein and a "
            "near-whole-chain guess passes. Which hits came from wide guesses, and how this run "
            "compares with the previous one, are in "
            "[`results/baseline_snapshot.md`](results/baseline_snapshot.md); the per-verdict "
            "breakdown is in [`results/failure_analysis.md`](results/failure_analysis.md).")


# --- README "Key results" block (short version, for the top of the file) --------------
def _side_file(name: str) -> dict:
    """A result file that sits next to benchmark.json but is not attached to it."""
    path = ROOT / "results" / name
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def key_results_block(data: dict) -> str:
    if not _live(data):
        why = "dry run" if data.get("dry_run") else data.get("status")
        return f"_No live results yet ({why}). Run `python scripts/run_benchmark.py`._"
    o = data["overall"]
    ei = data.get("error_injection") or {}
    # Latency and cost come from this benchmark run's own overall block, not from
    # results/workload.json, which aggregates every run ever logged and so would not
    # match the "N pairs, M runs each" caption under the table.
    ni = data.get("network_injection") or {}
    conc = _side_file("concurrency.json")
    BENCH = "`python scripts/run_benchmark.py --runs 3`"
    INJECT = "`python scripts/run_error_injection.py`"
    L = ["| Metric | Value | Reproduce |", "|---|---|---|",
         f"| Benchmark accuracy — agent (with tools) | {_f(o['agent']['mean_score'])} | {BENCH} |",
         f"| Benchmark accuracy — no-tool baseline | {_f(o['baseline']['mean_score'])} | {BENCH} |",
         f"| Verdict stability across runs — agent | {_f(o['agent']['stability'])} | {BENCH} |"]
    if ei.get("status") == "ok":
        inj = ei["summary"]
        L.append(f"| Injected data errors caught | {inj['caught']} / {inj['injected']} "
                 f"({inj['intercept_rate']:.0%}) | {INJECT} |")
    if ni.get("status") == "ok":
        nis = ni["summary"]
        rate = "n/a" if nis["degraded_rate"] is None else f"{nis['degraded_rate']:.0%}"
        L.append(f"| Network failures degraded cleanly (no crash, no invented value) | "
                 f"{nis['degraded']} / {nis['injected']} ({rate}) | {INJECT} |")
    L.append(f"| Time per query (median, agent) | {_f(o['agent']['median_latency_s'], '{:.1f}')} s | {BENCH} |")
    L.append(f"| Cost per query (mean, agent) | {_cost(o['agent']['mean_cost_usd'])} | {BENCH} |")
    if data.get("http_cache", {}).get("hit_rate") is not None:
        hc = data["http_cache"]
        # The command has to be the one that PRODUCED the number. `python -m agent.httpcache`
        # prints the calling process's own counters, which on a fresh clone are zero.
        L.append(f"| HTTP cache hit rate during that run | {hc['hit_rate']:.1%} "
                 f"({hc['hits']}/{hc['lookups']}) | {BENCH} |")
    rag = _side_file("rag_metrics.json")
    if rag.get("status") == "ok":
        RAGCMD = "`python scripts/run_rag_eval.py`"
        runs = {r["ablation"]: r["summary"] for r in rag["runs"]}
        full = runs.get("full", {})
        scored = full.get("questions_with_a_relevant_passage")
        total = full.get("questions")
        if full.get("intrinsic_hallucination_rate") is not None:
            L.append(f"| Literature answers with an *intrinsic* hallucination (contradicts the "
                     f"passage they cite) | {full['intrinsic_hallucination_rate']:.0%} of "
                     f"{full['generated']} | {RAGCMD} |")
            L.append(f"| Literature answers with an *extrinsic* hallucination (unsupported by "
                     f"any retrieved passage) | {full['extrinsic_hallucination_rate']:.0%} of "
                     f"{full['generated']} | {RAGCMD} |")
            L.append(f"| Literature answers whose every citation was verified | "
                     f"{full['citations_verified_rate']:.0%} of {full['generated']} | {RAGCMD} |")
        if full.get("recall_keyword") is not None:
            L.append(f"| Retrieval recall@5 — keyword arm vs dense arm | "
                     f"{full['recall_keyword']:.2f} vs {_f(full['recall_vector'])} "
                     f"(on {scored} of {total} questions that had a scorable passage) | {RAGCMD} |")
        no_rr = runs.get("no_rerank", {})
        if full.get("recall_after_rerank") is not None and no_rr.get("recall_after_rerank") is not None:
            delta = full["recall_after_rerank"] - no_rr["recall_after_rerank"]
            L.append(f"| Effect of cross-encoder reranking on recall@5 | "
                     f"{no_rr['recall_after_rerank']:.2f} without it, "
                     f"{full['recall_after_rerank']:.2f} with it ({delta:+.2f}) | {RAGCMD} |")
    if conc.get("status") == "ok" and conc.get("speedup_from_concurrency"):
        L.append(f"| Benchmark wall clock, sequential vs concurrent | "
                 f"{_f(conc['sequential_wall_clock_s'], '{:.1f}')} s -> "
                 f"{_f(conc['concurrent_wall_clock_s'], '{:.1f}')} s "
                 f"({conc['speedup_from_concurrency']}x) | "
                 f"`python scripts/measure_concurrency.py` |")
    L.append("")
    L.append(f"{len(data['cases'])} protein pairs, {data['runs_per_case']} run(s) each, model `{data['model']}`, "
             f"generated {data['generated_at']}. Full numbers, scoring rule and the training-data caveat for the "
             "baseline: [`results/benchmark.md`](results/benchmark.md), "
             "[`docs/benchmark_design.md`](docs/benchmark_design.md).")
    L += ["", _comparison_sentence(data)]
    return "\n".join(L)


# (path, marker name, render fn); a path may appear more than once (README.md has two blocks).
def t6_effect_block(_data: dict) -> str:
    """Rendered by scripts/t6_effect.py from the run files in results/t6_runs/."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import t6_effect
    return t6_effect.render(t6_effect.analyse())


BLOCKS = [
    ("README.md", "T6EFFECT", t6_effect_block),
    ("README.md", "KEYRESULTS", key_results_block),
    ("README.md", "BENCHMARK", readme_block),
    ("docs/business_case.md", "BUSINESS", business_block),
]


def _read(path: Path) -> str:
    with path.open(encoding="utf-8", newline="") as fh:      # keep the file's own line endings
        return fh.read()


def _replace(text: str, name: str, body: str) -> str:
    eol = "\r\n" if "\r\n" in text else "\n"
    pat = re.compile(rf"(<!-- GENERATED:{name}:START -->\r?\n).*?(\r?\n<!-- GENERATED:{name}:END -->)", re.S)
    if not pat.search(text):
        raise SystemExit(f"missing GENERATED:{name} markers")
    return pat.sub(lambda m: m.group(1) + body.replace("\n", eol) + m.group(2), text)


def render_all(root: Path = ROOT) -> dict[str, str]:
    data = _load(root)
    out: dict[str, str] = {}
    for rel, name, fn in BLOCKS:
        if rel not in out:
            out[rel] = _read(root / rel)
        out[rel] = _replace(out[rel], name, fn(data))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args(argv)
    new = render_all()
    stale = [rel for rel, text in new.items() if _read(ROOT / rel) != text]
    if args.check:
        print("up to date" if not stale else "OUT OF DATE: " + ", ".join(stale))
        return 1 if stale else 0
    for rel in stale:
        with (ROOT / rel).open("w", encoding="utf-8", newline="") as fh:
            fh.write(new[rel])
    print("updated: " + (", ".join(stale) if stale else "nothing (already up to date)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
