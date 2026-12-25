"""Fill the generated blocks of README.md, docs/results.md and docs/business_case.md
from results/*.json.

    python scripts/generate_docs.py           # rewrite the blocks
    python scripts/generate_docs.py --check   # exit 1 if any file is out of date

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
          ("- A benchmark case id does not mean the benchmark runner wrote the line. Any experiment that "
           "runs the agent over those cases lands in the same row - including the self-consistency "
           "sampling of step T10, whose samples are benchmark-agent runs and whose code was deleted when "
           "it showed no gain. The row is therefore a pooled average over more than one experiment, not "
           "one benchmark run. Per-day counts, which are the only mechanical handle on this because the "
           "log records no program name: "
           + ", ".join(f"{day} {n}" for day, n in (comp.get("benchmark_agent_lines_by_date") or {}).items())
           + ".") if comp.get("benchmark_agent_lines_by_date") else "",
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
# The tree the generator is currently reading. render_all() sets it, so a test can point the
# whole generator - benchmark.json AND every side file - at a sandbox and see the real
# "results are missing" behaviour. Before this, side files were always read from the real
# repository, so a sandbox could not exercise them at all.
_DATA_ROOT = ROOT


def _side_file(name: str) -> dict:
    """A result file that sits next to benchmark.json but is not attached to it."""
    path = _DATA_ROOT / "results" / name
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
    loop = _side_file("adaptive_loop.json")
    BENCH = "`python scripts/run_benchmark.py --runs 3`"
    LOOP = "`python scripts/run_loop_comparison.py --runs 3`"
    INJECT = "`python scripts/run_error_injection.py`"
    L = ["| Metric | Value | Reproduce |", "|---|---|---|",
         f"| Benchmark accuracy — agent (with tools, self-directed loop) | "
         f"{_f(o['agent']['mean_score'])} | {BENCH} |",
         f"| Benchmark accuracy — no-tool baseline | {_f(o['baseline']['mean_score'])} | {BENCH} |",
         f"| Verdict stability across runs — agent | {_f(o['agent']['stability'])} | {BENCH} |"]
    if loop and not loop.get("dry_run"):
        ls = loop["summary"]
        a, b = ls["agent"], ls["agent_scripted"]
        if a.get("mean_score") is not None and b.get("mean_score") is not None:
            delta = a["mean_score"] - b["mean_score"]
            # State a regression as a regression. The red line is explicit about this.
            if abs(delta) < 1e-9:
                read = "the same score"
            else:
                read = (f"{abs(delta):.3f} {'higher' if delta > 0 else 'LOWER'}"
                        f" than the scripted loop")
            L.append(f"| Self-directed loop vs the scripted loop — score | "
                     f"{_f(a['mean_score'])} vs {_f(b['mean_score'])}, {read} | {LOOP} |")
            L.append(f"| Self-directed loop vs the scripted loop — rounds and cost per run | "
                     f"{a['mean_rounds']:.1f} vs {b['mean_rounds']:.1f} model calls, "
                     f"${a['mean_cost_usd']:.4f} vs ${b['mean_cost_usd']:.4f} | {LOOP} |")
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
            named = full.get("answers_naming_a_residue_span")
            # A 0% rate over answers that named no span at all would read as a result it is
            # not. The caveat travels with the number, in the same cell.
            # A 0% rate over answers that named no span would read as a result it is not,
            # and "nothing to contradict" would be false once some of them do. The caveat
            # follows the data either way, in the same cell.
            if named is None or named >= full["generated"]:
                caveat = ""
            elif named == 0:
                caveat = (" — but none of them named a residue span, so the span check had "
                          "nothing to contradict")
            else:
                caveat = (f" — {named} of them named a residue span, so the span check "
                          f"applied to {named}; the other "
                          f"{full['generated'] - named} reported no numbers and could not be "
                          "contradicted")
            L.append(f"| Literature answers with an *intrinsic* hallucination (contradicts the "
                     f"passage they cite) | {full['intrinsic_hallucination_rate']:.0%} of "
                     f"{full['generated']}{caveat} | {RAGCMD} |")
            L.append(f"| Literature answers with an *extrinsic* hallucination (unsupported by "
                     f"any retrieved passage) | {full['extrinsic_hallucination_rate']:.0%} of "
                     f"{full['generated']}{caveat} | {RAGCMD} |")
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
    diag = _side_file("retrieval_diagnosis.json")
    if diag.get("summary"):
        ds = diag["summary"]
        by_context = ds["labels_loose"] - ds["labels_residue_context_only"]
        by_width = ds["labels_residue_context_only"] - ds["labels_fixed_rule"]
        L.append(f"| Relevance labels the loose rule produced, and what survives the fixed "
                 f"rule | {ds['labels_loose']} → {ds['labels_fixed_rule']} over "
                 f"{ds['cases']} cases ({by_context} removed for having no residue context, "
                 f"{by_width} for being wider than the interface) | "
                 f"`python scripts/diagnose_retrieval.py` |")
        attr = ds.get("attribution") or {}
        first = next((k for k in attr if k.startswith("as it was")), None)
        now = next((k for k in reversed(list(attr)) if k.startswith("as it is now")), None)
        if first and now:
            # Formatted outside the f-string on purpose: nesting the same quote inside an
            # f-string is PEP 701 and only parses on Python 3.12+, while this project
            # declares requires-python >= 3.11, which is also what CI runs.
            was = _f(attr[first]["vector"], "{:.2f}") if attr[first]["vector"] is not None \
                else "n/a"
            is_now = _f(attr[now]["vector"], "{:.2f}") if attr[now]["vector"] is not None \
                else "n/a"
            L.append(f"| Dense recall@{ds['k']} under the original measurement's corpus and "
                     f"labels, against the current ones | "
                     f"{was} → {is_now}"
                     f" (the full attribution table is in "
                     f"`results/retrieval_diagnosis.md`) | "
                     f"`python scripts/diagnose_retrieval.py` |")
        configs = ds.get("configurations") or {}
        if configs:
            best = max((v for v in configs.values() if v is not None), default=None)
            winners = [n for n, v in configs.items() if v == best]
            L.append(f"| Best measured retrieval configuration | {best:.2f} — "
                     f"{'; '.join(winners)} | `python scripts/diagnose_retrieval.py` |")
        models = ds.get("models") or {}
        if models:
            ranked = sorted(((v, m) for m, v in models.items() if v is not None), reverse=True)
            if ranked:
                L.append("| Embedding models compared (no biomedical-domain model is "
                         "available in the installed backend) | "
                         + ", ".join(f"`{m.split('/')[-1]}` {v:.2f}" for v, m in ranked)
                         + " | `python scripts/diagnose_retrieval.py --models` |")
    cons = _side_file("consistency.json")
    if cons.get("status") == "ok" and not cons.get("dry_run"):
        o = cons["overall"]
        if o.get("n1_mean_score") is not None and o.get("nN_mean_score") is not None:
            ratio = (f"{o['nN_total_cost_usd'] / o['n1_total_cost_usd']:.1f}x"
                     if o.get("n1_total_cost_usd") else "more")
            L.append(f"| Self-consistency sampling, N={cons['n']} consensus vs a single sample "
                     f"(tried, no gain — code removed) | {o['nN_mean_score']:.3f} vs "
                     f"{o['n1_mean_score']:.3f}, at {ratio} the cost "
                     f"(${o['n1_total_cost_usd']:.4f} → ${o['nN_total_cost_usd']:.4f}) | "
                     f"see `results/consistency.md`; the runner was deleted with the feature |")
    bud = _side_file("budgets.json")
    if bud.get("status") in ("ok", "over_budget"):
        verdict = ("all within budget" if bud["status"] == "ok"
                   else f"{len(bud['violations'])} over budget")
        if bud.get("enforced_from"):
            verdict += f" since {bud['enforced_from']}"
        # A waived breach that the headline does not mention is a hidden one: the cell has to
        # carry it, or "all within budget" reads as "no call ever breached".
        waived = bud.get("fixed_breaches") or []
        tail = ""
        if waived:
            each = "; ".join(f"{v['name']} {v['observed']:.0f} vs {v['budget']:.0f} "
                             f"{v['metric']}" for v in waived[:3])
            tail = (f", with {len(waived)} earlier breach(es) fixed in the code and still in "
                    f"the log ({each})")
        L.append(f"| Per-tool and per-run budgets (enforced in CI) | {verdict}: "
                 f"{bud['tool_calls_checked']} recorded tool call(s) across "
                 f"{bud['runs_checked']} run(s){tail} | `python scripts/check_budgets.py` |")
    cold = _side_file("cold_start.json")
    if cold.get("status") == "ok" and cold.get("seconds_to_first_200") is not None:
        L.append(f"| Cold start: steps from nothing to a demo answering on `/` | "
                 f"{cold['step_count']} steps, {cold['seconds_to_first_200']:.1f} s for the "
                 f"last one ({cold['source']}; uv install and wheel build not timed) | "
                 f"`python scripts/measure_cold_start.py` |")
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


def diagnosis_block(data: dict) -> str:
    """What the retrieval diagnosis measured, inside docs/rag_pipeline.md."""
    d = _side_file("retrieval_diagnosis.json")
    if not d or "summary" not in d:
        return "No measurement available: results/retrieval_diagnosis.json missing."
    s = d["summary"]
    k, scored, total = s["k"], s["cases_with_a_relevant_passage"], s["cases"]
    on, off = s["recall_with_query_prefix"], s["recall_without_query_prefix"]
    no_rr = s["recall_without_rerank"]
    L = [f"Measured by `{d['command']}` at {d['generated_at']} over {total} cases, of which "
         f"**{scored} have any passage that counts as relevant**. Three defects, only the "
         "third of them about retrieval quality:", "",
         f"1. **The labels counted any number range as a residue range.** The loose rule "
         f"produced {s['labels_loose']} labels across these cases; requiring residue context "
         f"leaves {s['labels_residue_context_only']}, and dropping construct-width ranges "
         f"leaves {s['labels_fixed_rule']}. Every removed label is listed in the JSON under "
         "`label_audit`.",
         "2. **The corpus was fetched newest-first and was too small.** `search_pubmed` sent "
         "no `sort`, so PubMed returned the newest papers naming both proteins and the "
         f"structural papers that state residues never arrived. With `sort=relevance` and "
         f"{s['retmax']} abstracts they do.",
         "3. **The query was embedded without the model's instruction prefix**, which "
         "`BAAI/bge-small-en-v1.5` is trained to expect on the query side only.", ""]
    L += [f"| arm | recall@{k} | without the query prefix | with rerank off |", "|---|---|---|---|"]
    for arm in ("vector", "keyword", "fused_before_rerank", "final_after_rerank"):
        fmt = lambda v: "n/a" if v is None else f"{v:.2f}"      # noqa: E731
        L.append(f"| {arm.replace('_', ' ')} | {fmt(on[arm])} | {fmt(off[arm])} | "
                 f"{fmt(no_rr[arm])} |")
    L.append("")
    same_prefix = on["vector"] == off["vector"]
    L.append(f"**The query prefix changed nothing measurable here** "
             f"({on['vector']:.2f} either way)." if same_prefix else
             f"The query prefix moved dense recall from {off['vector']:.2f} to "
             f"{on['vector']:.2f}.")
    L.append("It was fixed because the model is asymmetric and embedding both sides bare is "
             "wrong whatever the metric says, not because it bought anything on these cases.")
    L.append("")
    configs = s.get("configurations") or {}
    if configs:
        best = max((v for v in configs.values() if v is not None), default=None)
        winners = [n for n, v in configs.items() if v == best]
        L += [f"| configuration | recall@{k} |", "|---|---|"]
        for name, value in configs.items():
            mark = " **(best measured)**" if value is not None and value == best else ""
            L.append(f"| {name} | {'n/a' if value is None else f'{value:.2f}'}{mark} |")
        L += ["", f"The best measured configuration is {' and '.join(winners)}. "
              "The keyword arm is the weak one on this corpus and reciprocal rank fusion "
              "costs more than it adds — fusing a weak ranking with a better one drags the "
              "better one down, which is why the fused row sits below the vector row. The "
              "cross-encoder is what recovers it. **No arm is switched off**: the current "
              "default is already tied for best end to end, and switching one off on "
              f"{scored} scored cases would be over-fitting. What this does reverse is the "
              "earlier conclusion that reranking hurt, and the attribution table in "
              "`results/retrieval_diagnosis.md` says why: on the corpus that conclusion was "
              "measured on, reranking did lower recall under every labelling rule. It was "
              "right about its corpus, and the corpus is what changed under it.", ""]
    models = s.get("models") or {}
    if models:
        L += ["fastembed, the installed backend, ships **no biomedical-domain embedding "
              "model**; PubMedBERT and its relatives need sentence-transformers and torch. "
              "The domain question is therefore answered only by comparison between general "
              "models, and the gap a domain model might close is not measured:", "",
              f"| embedding model | recall@{k} |", "|---|---|"]
        for name, value in models.items():
            L.append(f"| `{name}` | {'n/a' if value is None else f'{value:.2f}'} |")
        L += ["", "The default is left where it is: the spread between the two leading models "
              "is a single passage on four cases, which is not evidence for a swap.", ""]
    return "\n".join(L)


def rag_findings_block(data: dict) -> str:
    """The measurement summary inside docs/rag_pipeline.md, so its numbers cannot go stale."""
    rag = _side_file("rag_metrics.json")
    if rag.get("status") != "ok":
        return f"No measurement available: {rag.get('reason', 'results/rag_metrics.json missing')}."
    runs = {r["ablation"]: r["summary"] for r in rag["runs"]}
    full, no_rr = runs.get("full", {}), runs.get("no_rerank", {})
    scored, total = full.get("questions_with_a_relevant_passage"), full.get("questions")
    gen_total = sum(r["summary"].get("generated", 0) for r in rag["runs"])
    named = sum(r["summary"].get("answers_naming_a_residue_span", 0) for r in rag["runs"])
    k = full.get("top_k", 5)
    vec, kw = full.get("recall_vector"), full.get("recall_keyword")
    with_rr, without_rr = full.get("recall_after_rerank"), no_rr.get("recall_after_rerank")
    L = [f"Measured by `python scripts/run_rag_eval.py` at {rag['generated_at']} over "
         f"{total} questions, of which **{scored} had any passage that counts as relevant** "
         "under the numeric definition above. Every recall figure below rests on those "
         f"{scored}. They are reported because the alternative is reporting nothing, not "
         "because they settle anything.", "",
         "These numbers supersede the first measurement of this pipeline, which was taken "
         "before `results/retrieval_diagnosis.md` found that the corpus was fetched in "
         "PubMed's own order and held almost no passage stating an interface residue. That "
         "report's attribution table holds each factor fixed in turn: the corpus is what the "
         "original figures came from, and the labelling rule - also too loose - moved them "
         "little. The earlier figures are superseded, not reinterpreted.", ""]

    # Which arm won is a fact in the data, not a story to be written around it.
    if vec is not None and kw is not None:
        if vec > kw:
            lead = (f"* **The dense arm carried retrieval; the keyword arm did not.** Dense "
                    f"recall@{k} was {vec:.2f} against the keyword arm's {kw:.2f}. The keyword "
                    "arm is kept because it is what matches an exact identifier - an accession "
                    "or a residue number written the way the question writes it - and because "
                    "this evaluation cannot see a paraphrase at all.")
        elif kw > vec:
            lead = (f"* **The keyword arm carried retrieval; the dense arm did not.** Dense "
                    f"recall@{k} was {vec:.2f} against the keyword arm's {kw:.2f}. The target "
                    "is a residue range, and exact numbers are what embeddings are worst at "
                    "and BM25 is best at. The dense arm is kept because it is the half that "
                    "finds paraphrases, which this evaluation cannot see.")
        else:
            lead = (f"* **Neither arm led**: dense and keyword recall@{k} were both "
                    f"{vec:.2f}, so this measurement does not separate them.")
        L.append(lead)

    if with_rr is not None and without_rr is not None:
        changed = full.get("rerank_changed_top_k")
        if with_rr > without_rr:
            L.append(f"* **The cross-encoder reranker helped**: recall@{k} {without_rr:.2f} "
                     f"without it, {with_rr:.2f} with it, changing the top-k on {changed} of "
                     f"{total} questions. This reverses the first measurement of this "
                     "stage. `results/retrieval_diagnosis.md` attributes the reversal: on "
                     "the corpus the first measurement used, reranking did lower recall "
                     "under every labelling rule - that finding was right about its corpus, "
                     "and the corpus is what changed under it.")
        elif without_rr > with_rr:
            L.append(f"* **The cross-encoder reranker made retrieval worse**: recall@{k} "
                     f"{without_rr:.2f} without it, {with_rr:.2f} with it, changing the top-k "
                     f"on {changed} of {total} questions - the something it does is demoting "
                     f"the passages that carry the residue ranges. `{rag['rerank_model']}` is "
                     "trained on web-search relevance, where a passage dense with digits is "
                     "usually not the answer; here it is. **Recommendation: `RAG_RERANK=off` "
                     f"on this corpus.** The default is left on, because flipping it on "
                     f"{scored} scored questions would be over-fitting to almost no data.")
        else:
            L.append(f"* **Reranking changed nothing measurable**: recall@{k} {with_rr:.2f} "
                     f"either way, on {changed} of {total} questions where it moved the top-k.")
    if gen_total:
        rate_i = f"{full['intrinsic_hallucination_rate']:.0%}"
        rate_e = f"{full['extrinsic_hallucination_rate']:.0%}"
        ver = f"{full['citations_verified_rate']:.0%}"
        bullet = [f"* **Hallucination rates: {rate_i} intrinsic and {rate_e} extrinsic over "
                  f"{full['generated']} answers, with {ver} of citations verified.** "
                  f"{named} of the {gen_total} answers generated across all configurations "
                  "named a residue span at all"]
        if named == 0:
            bullet.append(" - the check is span-based, so it had nothing to contradict. The "
                          "rates say nothing was invented, not that a span-level claim "
                          "survived checking.")
        else:
            bullet.append(", so unlike the first measurement of this pipeline the span check "
                          "had something to check.")
        # What the flagged answers actually did, when the run recorded the spans.
        flagged = []
        for run in rag["runs"]:
            for q in run["per_question"]:
                g = q.get("generation") or {}
                if g.get("extrinsic_hallucination") and g.get("extrinsic_spans"):
                    flagged.append((q["case"], g["extrinsic_spans"], g.get("retrieved_spans") or []))
        if flagged:
            case, bad, got = flagged[0]
            pair = lambda xs: ", ".join(f"{a}-{b}" for a, b in xs) or "none"   # noqa: E731
            bullet.append(f" The flagged answers are in the JSON with their spans: on "
                          f"`{case}` the answer claimed {pair(bad)} while the retrieved "
                          f"passages state {pair(got)}. Read the pair before reading the "
                          "rate - an answer that moves a retrieved span by one residue and "
                          "an answer that invents a region both count as one extrinsic "
                          "hallucination here, and they are not the same failure.")
        elif any((q.get("generation") or {}).get("extrinsic_hallucination")
                 for run in rag["runs"] for q in run["per_question"]):
            bullet.append(" This run predates the fields that record which spans were "
                          "flagged, so the JSON has the verdict without the spans.")
        L.append("".join(bullet))
    return "\n".join(L)


def truth_robustness_block(_data: dict) -> str:
    """How much the score moved when the ground truth itself was rebuilt.

    Reads results/ground_truth_change.json, written by scripts/compare_ground_truth.py. This
    is a property of the benchmark, not of the agent: it says whether the measurement depends
    on which contact criterion defines a contact.
    """
    d = _side_file("ground_truth_change.json")
    if not all(k in d for k in ("overall", "shapes", "scores")):
        # Missing, BLOCKED or any other shape this block cannot read: fall silent rather than
        # print numbers while the rest of the document says there are no results.
        return "Pending — run `python scripts/compare_ground_truth.py`."
    o = d["overall"]
    shapes = d["shapes"]
    old_n = sum(s["old"]["n"] for s in shapes)
    new_n = sum(s["new"]["n"] for s in shapes)
    removed = old_n - new_n
    pct = round(100 * removed / old_n)
    worst = min(shapes, key=lambda s: s["d_n"])
    # Counted from the per-run verdicts, not asserted: if a verdict ever does move, this
    # number moves with it and the sentence below stops being true out loud.
    flips = sum(1 for c in d["scores"].values() for r in c["runs"]
                for acc, v in r["old_per_protein"].items() if r["new_per_protein"][acc] != v)
    all_subset = all(s["precision_against_old"] == 1.0 for s in shapes)
    L = [
        f"The ground truth was rebuilt from a different source on {d['new_source']} "
        f"(was `{d['old_source']}`) and **{removed} of {old_n} truth residues disappeared "
        f"({pct}%)** across the {len(shapes)} protein sides — the largest single loss is "
        f"{worst['case']}'s {worst['uniprot']}, {worst['old']['n']} → {worst['new']['n']}.",
        "",
        "Re-scoring the same submitted predictions against the new truth, with "
        "`agent/scoring.py` untouched and no run repeated:",
        "",
        "| | old truth (`" + d["old_source"] + "`) | new truth (`" + d["new_source"] + "`) |",
        "|---|---|---|",
        f"| Benchmark accuracy | {o['old_mean']:.4f} | **{o['new_mean']:.4f}** |",
        f"| Protein-level hits | {o['old_protein_hits']}/{o['protein_verdicts']} | "
        f"{o['new_protein_hits']}/{o['protein_verdicts']} |",
        f"| Protein verdicts that changed | — | **{flips} of {o['protein_verdicts']}** |",
        "",
        (f"Not two changes cancelling: checked one by one, **none of the "
         f"{o['protein_verdicts']} per-protein 0/0.5/1 verdicts moved**"
         if flips == 0 else
         f"**{flips} of the {o['protein_verdicts']} per-protein verdicts moved**, so part of "
         f"the unchanged total is cancellation")
        + f", over {o['n_runs']} recorded runs. So the "
        "benchmark is not sensitive to which contact criterion defines a contact — change the "
        "definition and the conclusion is the same.",
    ]
    if all_subset:
        L += ["", "Precision against the old truth is 1.00 on every side, so the new sets are a "
              "strict subset: the new source is stricter, not in conflict."]
    L += ["", "This was free — it came out of replacing a retired data source, not out of an "
          "experiment run to produce it. It is evidence about the benchmark's credibility, and "
          "it cuts the other way too: a measurement this insensitive to the truth definition is "
          "also one that would not notice a better definition."]
    return "\n".join(L)


def headline_block(_data: dict) -> str:
    """The three numbers on README's first screen.

    Every value is read from a result file: results/topk_sweep.json for retrieval, and
    results/benchmark_change.json for the end-to-end row, whose "before" side is read out of
    git by scripts/compare_benchmark_runs.py rather than typed.
    """
    sweep = _side_file("topk_sweep.json")
    change = _side_file("benchmark_change.json")
    rows = []
    if sweep.get("mean"):
        m = sweep["mean"]
        lo = m[str(min(int(k) for k in m))]["unreranked"]
        hi = m["20"]["reranked_span_bonus"] if "20" in m else None
        if lo is not None and hi is not None:
            rows.append(
                f"| **Literature retrieval recall** | **{lo:.3f} → {hi:.3f}** | "
                f"`top_k` 5 → 20 plus a residue-range signal in the reranker; "
                f"offline, no LLM | `python scripts/measure_retrieval_depth.py --sweep` |")
    ag = (change.get("sides") or {}).get("agent") or {}
    if ag.get("pct"):
        pct, before, after = ag["pct"], ag["before"], ag["after"]
        rows.append(
            f"| **Cost and latency per query** | **{pct['mean_cost_usd']:+.0f}% cost, "
            f"{pct['median_latency_s']:+.0f}% latency** | "
            f"${before['mean_cost_usd']:.5f} → ${after['mean_cost_usd']:.5f} and "
            f"{before['median_latency_s']:.1f}s → {after['median_latency_s']:.1f}s: better "
            f"evidence arrives earlier, so the loop runs fewer turns | "
            f"`python scripts/compare_benchmark_runs.py` |")
        rows.append(
            f"| **Benchmark, protein-level verdicts** | "
            f"**{after['protein_hits']}/{after['protein_total']}** | "
            f"score {after['mean_score']:.3f} against a no-tool baseline's "
            f"{(change['sides']['baseline']['after']['mean_score']):.3f}; "
            f"5 pairs × {change.get('runs_per_case')} runs. The baseline moved more than the "
            f"agent did between these two runs, so read the gap with that in mind | "
            f"`python scripts/run_benchmark.py --runs 3` |")
    if not rows:
        return "Pending — run `python scripts/measure_retrieval_depth.py --sweep` and " \
               "`python scripts/compare_benchmark_runs.py`."
    return "\n".join(["| | | what it is | reproduce |", "|---|---|---|---|", *rows])


BLOCKS = [
    ("README.md", "HEADLINE", headline_block),
    ("docs/results.md", "T6EFFECT", t6_effect_block),
    ("docs/results.md", "KEYRESULTS", key_results_block),
    ("docs/results.md", "TRUTHROBUSTNESS", truth_robustness_block),
    ("docs/results.md", "BENCHMARK", readme_block),
    ("docs/business_case.md", "BUSINESS", business_block),
    ("docs/rag_pipeline.md", "RAGFINDINGS", rag_findings_block),
    ("docs/rag_pipeline.md", "DIAGNOSIS", diagnosis_block),
]


def _relocate_links(rel: str, body: str) -> str:
    """Generated bodies are written as if they lived at the repo root. Files under docs/
    need those relative links rewritten so they still resolve."""
    if rel != "docs/results.md":
        return body
    return (body.replace("](results/", "](../results/")
                .replace("](docs/", "](")
                .replace("`results/", "`../results/")
                .replace("`docs/", "`"))


def copy_inputs_to(dest: Path, root: Path = ROOT) -> Path:
    """Copy everything the generator reads and writes into `dest`, for a test sandbox.

    This lives next to BLOCKS on purpose: the list of files the generator touches is this
    module's knowledge, and when a block is added, the sandboxes in the test suite should
    follow without each one having to be edited.
    """
    import shutil
    (dest / "docs").mkdir(parents=True, exist_ok=True)
    (dest / "results").mkdir(parents=True, exist_ok=True)
    for rel in sorted({rel for rel, _, _ in BLOCKS}):
        shutil.copy(root / rel, dest / rel)
    for side in sorted((root / "results").glob("*.json")):
        shutil.copy(side, dest / "results" / side.name)
    return dest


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
    global _DATA_ROOT
    previous, _DATA_ROOT = _DATA_ROOT, root
    try:
        data = _load(root)
        out: dict[str, str] = {}
        for rel, name, fn in BLOCKS:
            if rel not in out:
                out[rel] = _read(root / rel)
            out[rel] = _replace(out[rel], name, _relocate_links(rel, fn(data)))
        return out
    finally:
        _DATA_ROOT = previous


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
