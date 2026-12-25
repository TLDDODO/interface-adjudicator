"""Benchmark runner: agent vs no-tool baseline on the benchmark pairs.

`run_benchmark()` returns the data written to results/benchmark.json; `render_markdown()`
turns that JSON (and only that JSON) into results/benchmark.md. Latency and cost come
from the run-log lines (results/runs.jsonl) that each run appends (S3).

--dry-run uses a scripted fake client: it exercises the plumbing only. Its predictions
are meaningless placeholders by construction, so dry-run scores are NOT accuracy and
the output says so.
"""
from __future__ import annotations
import asyncio
import json
import os
import statistics
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from . import baseline as baseline_mod
from . import httpcache, run_agent, runlog, scoring
from .cases import Case, load_case
from .llm_client import MODEL
from .runlog import load_pricing


def load_cases(folder) -> list[Case]:
    return [load_case(p) for p in sorted(Path(folder).glob("*.yaml"))]


# --- dry-run fake ---------------------------------------------------------------------
def _fake_clients(case: Case):
    """Scripted stand-ins. The placeholder prediction (residues 1-10) is fixed and blind
    to the ground truth, so a dry run cannot look like a real result."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
    from fakes import FakeClient
    regions = [{"uniprot": case.uniprot_a, "start": 1, "end": 10},
               {"uniprot": case.uniprot_b, "start": 1, "end": 10}]
    agent = FakeClient([
        lambda m: ("Check for MD evidence.", [("get_md_interface_scores", {})]),
        lambda m: ("Submit placeholder.", [("submit_adjudication", {
            "consensus_interface": [], "disputed": [], "confidence": 0.0,
            "reasoning": "dry run placeholder", "predicted_regions": regions})]),
    ])
    base = FakeClient([lambda m: (json.dumps({"regions": regions, "confidence": 0.0}), [])])
    return agent, base


# --- one run ----------------------------------------------------------------------------
def _new_log_lines(path: Path, before: int) -> list[dict]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[before:]
        return [json.loads(x) for x in lines]
    except Exception:
        return []


def _log_len(path: Path) -> int:
    try:
        return len(path.read_text(encoding="utf-8").splitlines())
    except Exception:
        return 0


def _one(arm: str, case: Case, model: str, max_steps: int, log_path: Path, dry_run: bool) -> dict:
    """One run. `log_path` is this run's own file, so nothing has to be diffed out of a
    shared log and concurrent runs cannot claim each other's line."""
    truth = case.ground_truth["interface_residues"]
    rec = {"arm": arm, "error": None, "predicted_regions": None}
    saved = (run_agent.make_client, baseline_mod.make_client)
    try:
        if dry_run:
            agent_c, base_c = _fake_clients(case)
            run_agent.make_client = lambda: agent_c
            baseline_mod.make_client = lambda: base_c
        if arm in {"agent", "agent_scripted"}:
            result, _ = run_agent.run(case.goal, model=model, max_steps=max_steps,
                                      verbose=False, case=case,
                                      adaptive=arm == "agent")
        else:
            result, _ = baseline_mod.run_baseline(case, model=model)
        regions = (result or {}).get("predicted_regions")
        rec["predicted_regions"] = regions
        # Whether the loop convened a debate for this run, and over what. Recorded per run so
        # the report can say which cases trigger it instead of only that the feature exists.
        rec["debate"] = [
            {"uniprot": d.get("uniprot"),
             "agreement": (d.get("conflict") or {}).get("agreement"),
             "sides": [x.get("source_kind") for x in (d.get("conflict") or {}).get("sides", [])],
             "summary": (d.get("conflict") or {}).get("summary"),
             "verdict": {k: v for k, v in (d.get("verdict") or {}).items()
                         if k in ("contradicts_literature_expectation",
                                  "true_interface_experimentally_known",
                                  "confidence_in_contradiction",
                                  "confidence_in_which_side_is_right",
                                  "recommendation", "status")}}
            for d in ((result or {}).get("debate") or [])]
        if regions is None:
            rec["error"] = "no predicted_regions submitted"
    except Exception as exc:                       # an API/network failure is a failed run, not hidden
        rec["error"] = f"{type(exc).__name__}: {exc}"[:200]
    finally:
        run_agent.make_client, baseline_mod.make_client = saved
    s = scoring.score_case(rec["predicted_regions"], truth)
    rec.update(score=s["score"], per_protein=s["per_protein"])
    kind = "baseline" if arm == "baseline" else "agent"
    lines = [x for x in _new_log_lines(log_path, 0) if x.get("kind") == kind]
    line = lines[-1] if lines else {}
    stop = line.get("stop") or {}
    counts = stop.get("evidence_counts") or {}
    total = sum(counts.values())
    rec.update(latency_s=line.get("wall_clock_s"), cost_usd=line.get("cost_usd"),
               llm_calls=line.get("llm_calls"),
               tools=line.get("tools") if arm != "baseline" else [],
               # For the loop comparison: how it stopped, and how much of what it
               # collected came back pending.
               stop_reason=stop.get("reason"), loop=stop.get("loop"),
               pending_share=round(counts.get("pending", 0) / total, 4) if total else None,
               still_unsupported=len(stop.get("still_unsupported") or []))
    return rec


# --- aggregation ------------------------------------------------------------------------
def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _median(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def _summarise(runs: list[dict]) -> dict:
    hits = [tuple(sorted((a, p["hit"]) for a, p in r["per_protein"].items())) for r in runs]
    modal = Counter(hits).most_common(1)[0][1] if hits else 0
    return {"n_runs": len(runs),
            "n_errors": sum(1 for r in runs if r["error"]),
            "mean_score": _mean([r["score"] for r in runs]),
            "protein_hits": sum(p["hit"] for r in runs for p in r["per_protein"].values()),
            "protein_total": sum(len(r["per_protein"]) for r in runs),
            "stability": modal / len(runs) if runs else None,
            "median_latency_s": _median([r["latency_s"] for r in runs]),
            "mean_cost_usd": _mean([r["cost_usd"] for r in runs])}


def _case_block(case: Case, runs: dict) -> dict:
    block = {"id": case.id, "pair": f"{case.name_a}-{case.name_b}",
             "uniprot": [case.uniprot_a, case.uniprot_b],
             "ground_truth_pdb": case.ground_truth["pdb"]}
    for arm, arm_runs in runs.items():
        block[arm] = {**_summarise(arm_runs), "runs": arm_runs}
    return block


DEFAULT_CONCURRENCY = 4


def resolve_concurrency(concurrency: int | None, dry_run: bool) -> int:
    """Runs in flight at once. A dry run is forced to 1: its fake clients are injected by
    replacing module-level functions, which is not safe to do from several runs at once,
    and agent/baseline.py must not be changed to take a client argument."""
    if dry_run:
        return 1
    if concurrency is None:
        raw = os.environ.get("BENCHMARK_CONCURRENCY")
        try:
            concurrency = int(raw) if raw else DEFAULT_CONCURRENCY
        except ValueError:
            concurrency = DEFAULT_CONCURRENCY
    return max(1, concurrency)


ARMS = ("agent", "baseline")        # the default pair; the loop comparison passes its own


async def _gather(cases: list[Case], n_runs: int, model: str, max_steps: int, log_path: Path,
                  dry_run: bool, concurrency: int, arms: tuple[str, ...] = ARMS) -> list[dict]:
    """Run every (case, arm, repeat) with at most `concurrency` in flight, then reassemble
    the results in the original order. Each run writes its own log file; the lines are
    appended to the shared log afterwards, one run at a time."""
    semaphore = asyncio.Semaphore(concurrency)
    append_lock = asyncio.Lock()
    tmp = tempfile.TemporaryDirectory()

    async def one(case: Case, arm: str, i: int) -> dict:
        per_run = Path(tmp.name) / f"{case.id}.{arm}.{i}.jsonl"
        token = runlog.LOG_PATH.set(str(per_run))        # inherited by the worker thread
        try:
            async with semaphore:
                rec = await asyncio.to_thread(_one, arm, case, model, max_steps, per_run, dry_run)
        finally:
            runlog.LOG_PATH.reset(token)
        rec["run"] = i + 1
        async with append_lock:
            _append_log(log_path, per_run)
        return rec

    try:
        jobs = [(case, arm, i) for case in cases for i in range(n_runs) for arm in arms]
        results = await asyncio.gather(*(one(*job) for job in jobs))
        by_case: dict[str, dict[str, list[dict]]] = {
            c.id: {arm: [] for arm in arms} for c in cases}
        for (case, arm, _), rec in zip(jobs, results):
            by_case[case.id][arm].append(rec)
        for runs in by_case.values():                    # gather preserves order within an arm
            for arm_runs in runs.values():
                arm_runs.sort(key=lambda r: r["run"])
        return [_case_block(case, by_case[case.id]) for case in cases]
    finally:
        tmp.cleanup()


def _append_log(shared: Path, per_run: Path) -> None:
    try:
        text = per_run.read_text(encoding="utf-8")
    except Exception:
        return
    if not text.strip():
        return
    try:
        shared.parent.mkdir(parents=True, exist_ok=True)
        with shared.open("a", encoding="utf-8") as fh:
            fh.write(text if text.endswith("\n") else text + "\n")
    except Exception:
        pass                                             # a log write must not fail a run


def run_benchmark(cases: list[Case], n_runs: int, dry_run: bool = False, model: str = MODEL,
                  max_steps: int = 12, log_path: str | Path | None = None,
                  concurrency: int | None = None, arms: tuple[str, ...] = ARMS) -> dict:
    tmp = None
    if dry_run and log_path is None:               # dry runs never touch results/runs.jsonl
        tmp = tempfile.TemporaryDirectory()
        log_path = Path(tmp.name) / "runs.jsonl"
    log_path = Path(log_path or os.environ.get("RUNLOG_PATH", "results/runs.jsonl"))
    prev_env = os.environ.get("RUNLOG_PATH")
    os.environ["RUNLOG_PATH"] = str(log_path)
    started = time.perf_counter()
    httpcache.reset_stats()
    try:
        out_cases = asyncio.run(_gather(cases, n_runs, model, max_steps, log_path, dry_run,
                                        resolve_concurrency(concurrency, dry_run), arms))
    finally:
        if prev_env is None:
            os.environ.pop("RUNLOG_PATH", None)
        else:
            os.environ["RUNLOG_PATH"] = prev_env
    wall_clock_total_s = round(time.perf_counter() - started, 3)
    overall = {}
    for arm in arms:
        allruns = [r for c in out_cases for r in c[arm]["runs"]]
        s = _summarise(allruns)
        s["stability"] = _mean([c[arm]["stability"] for c in out_cases])
        overall[arm] = s
    if tmp:
        tmp.cleanup()
    try:
        pricing_checked = load_pricing().get("last_checked")
    except Exception:
        pricing_checked = None
    return {"status": "ok", "dry_run": dry_run, "model": model, "runs_per_case": n_runs,
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "scoring": {"recall_min": scoring.RECALL_MIN, "max_span_ratio": scoring.MAX_SPAN_RATIO},
            "concurrency": resolve_concurrency(concurrency, dry_run),
            "wall_clock_total_s": wall_clock_total_s,
            "http_cache": httpcache.stats(),
            "pricing_last_checked": pricing_checked, "cases": out_cases, "overall": overall}


def blocked(reason: str) -> dict:
    return {"status": "BLOCKED", "reason": reason, "dry_run": False}


# --- report (reads only the JSON) --------------------------------------------------------
def _f(x, fmt="{:.2f}", none="n/a"):
    return none if x is None else fmt.format(x)


def _cost(x):
    return "n/a" if x is None else f"${x:.4f}"


def _row(name, pair, gt, a, b):
    hits = lambda s: f"{s['protein_hits']}/{s['protein_total']}"
    return (f"| {name} | {pair} | {gt} | {_f(a['mean_score'])} | {_f(b['mean_score'])} | "
            f"{hits(a)} | {hits(b)} | {_f(a['stability'])} / {_f(b['stability'])} | "
            f"{_f(a['median_latency_s'], '{:.1f}')} / {_f(b['median_latency_s'], '{:.1f}')} | "
            f"{_cost(a['mean_cost_usd'])} / {_cost(b['mean_cost_usd'])} |")


def render_markdown(data: dict) -> str:
    if data.get("status") != "ok":
        return (f"# Benchmark results\n\n**{data.get('status')}** — {data.get('reason', '')}\n\n"
                "No numbers were produced.\n")
    sc = data["scoring"]
    L = ["# Benchmark results: agent vs no-tool baseline", ""]
    if data["dry_run"]:
        L += ["> **DRY RUN — plumbing check only.** The fake client submits a fixed placeholder "
              "prediction that ignores the evidence, so the scores below are NOT accuracy.", ""]
    L += [f"Model `{data['model']}`; {data['runs_per_case']} run(s) per case and arm; generated "
          f"{data['generated_at']}; prices last checked {data['pricing_last_checked']}.", "",
          "| case | pair | truth PDB | agent score | baseline score | agent hits | baseline hits | "
          "stability (agent / baseline) | median latency s (agent / baseline) | "
          "mean cost (agent / baseline) |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for c in data["cases"]:
        L.append(_row(c["id"], c["pair"], c["ground_truth_pdb"], c["agent"], c["baseline"]))
    o = data["overall"]
    L.append(_row("**overall**", "all pairs", "-", o["agent"], o["baseline"]))
    diff = None
    if o["agent"]["mean_score"] is not None and o["baseline"]["mean_score"] is not None:
        diff = o["agent"]["mean_score"] - o["baseline"]["mean_score"]
    ei = data.get("error_injection")
    L_ei = _render_error_injection(ei) if ei else []
    ni = data.get("network_injection")
    if ni:
        L_ei += _render_network_injection(ni)
    if data.get("workload", {}).get("status") == "ok":
        L_ei += _render_workload(data["workload"])
    L += ["", f"Overall accuracy: agent {_f(o['agent']['mean_score'])}, baseline "
          f"{_f(o['baseline']['mean_score'])}; agent minus baseline {_f(diff, '{:+.2f}')}. "
          f"Failed runs (counted as misses): agent {o['agent']['n_errors']}, "
          f"baseline {o['baseline']['n_errors']}.", "",
          "## How to read this", "",
          f"- **Scoring** (docs/benchmark_design.md, section 4): a protein is a hit when the predicted "
          f"region covers at least {sc['recall_min']:.0%} of its true interface residues and is at most "
          f"{sc['max_span_ratio']:g} times the true span; a case scores the mean of its two proteins. "
          "\"hits\" counts protein-level hits over all runs.",
          "- **Baseline** = the same model with no tools, answering from its own knowledge. The model "
          "may have seen these classic complexes in training, so the baseline is a measure of how much "
          "the model can recite; the difference between agent and baseline is what the tools add over "
          "\"the model remembering the answer\". A baseline that scores as well as the agent means the "
          "tools added nothing measurable on these cases.",
          f"- **Small sample**: {len(data['cases'])} pairs, {data['runs_per_case']} run(s) each. Differences "
          "are indicative, not statistically established.",
          "- **Runs vary**: the model is not deterministic, so re-running the benchmark can change the "
          "scores (an earlier run of this benchmark scored differently). Compare only within one run.",
          "- **Leakage**: the agent never sees any experimental complex of the pair, nor its papers "
          "(docs/benchmark_design.md, section 5). The baseline gets only names and accessions, so "
          "training-data memory is its only source.",
          "- Latency and cost come from the run logs in results/runs.jsonl; costs use "
          "config/pricing.yaml (third-party price map, see its source note).", ""]
    return "\n".join(L + L_ei)


ATTACHED = ("error_injection", "network_injection", "workload")   # <name>.json next to benchmark.json


def _render_network_injection(ni: dict) -> list[str]:
    """Upstream-failure degradation: did a tool report the failure, or invent a value?"""
    if ni.get("status") != "ok":
        return ["## Network-failure degradation", "", f"No result: {ni.get('status')}.", ""]
    s = ni["summary"]
    rate = "n/a" if s["degraded_rate"] is None else f"{s['degraded_rate']:.0%}"
    L = ["## Network-failure degradation", "",
         f"Each upstream failure below is injected at the HTTP layer with the cache off, and the "
         f"tool's own output is judged: *degraded* means it reported the failure and returned "
         f"nothing it had not checked; *fabricated* means it returned a value anyway; *crashed* "
         f"means an exception escaped.", "",
         f"**{s['degraded']} of {s['injected']} degraded cleanly ({rate})** - "
         f"crashed {s['crashed']}, fabricated {s['fabricated']}.", "",
         "| injected failure | tool path | outcome |", "|---|---|---|"]
    for c in ni["cases"]:
        L.append(f"| {c['description']} | `{c['probe']}` | {c['outcome']} |")
    return L + [""]


def _render_workload(w: dict) -> list[str]:
    L = ["## Workload per query", "",
         f"Measured from the run log ({w['source']}), not estimated. Data API calls are requests our code "
         "made to PDBe, UniProt and PubMed (attempted, including failed ones); records are what came back "
         "from or were checked against those sources, plus rows read from the local MD result file. "
         f"Log lines written before these counters existed ({w['excluded_lines_without_activity']}) are "
         "excluded. **Manual (human) effort was not measured**, so nothing here compares against it.", "",
         "| queries | tool calls | databases reached | data API calls | LLM calls | records processed | "
         "median time s | mean cost |", "|---|---|---|---|---|---|---|---|"]
    names = {"benchmark_agent": "agent (benchmark pairs)", "benchmark_baseline": "no-tool baseline",
             "other_agent": "agent (non-benchmark: web app / CLI use)",
             "other_debate": "debate (no benchmark case recorded: web app / CLI use)"}
    comp = w.get("log_composition") or {}
    rows = []
    for key, g in w["groups"].items():
        rows.append(f"| {names.get(key, key)}: {g['queries']} | {_f(g['mean_tool_calls'], '{:.1f}')} | "
                    f"{_f(g['mean_databases'], '{:.1f}')} | {_f(g['mean_data_api_calls'], '{:.1f}')} | "
                    f"{_f(g['mean_llm_calls'], '{:.1f}')} | {_f(g['mean_records_processed'], '{:.0f}')} | "
                    f"{_f(g['median_wall_clock_s'], '{:.1f}')} | {_cost(g['mean_cost_usd'])} |")
    L += rows + ["", "Means per query. Databases reached: " + "; ".join(
        f"{names.get(k, k)}: {', '.join(g['databases_used']) or 'none'}" for k, g in w["groups"].items()) + ".", ""]
    if comp:
        kinds = ", ".join(f"{n} {k}" for k, n in comp["non_benchmark_by_kind"].items()) or "none"
        L += [f"Log composition: {comp['benchmark_case_lines']} of {w['log_lines']} lines carry a "
              f"benchmark case id (the log does not record which program wrote them). The other {comp['non_benchmark_lines']} ({kinds}) "
              "carry no benchmark case id, so they are treated as queries run through the web app or the CLI; "
              "they are reported separately and are not part of any benchmark score.", ""]
    return L


def _render_error_injection(ei: dict) -> list[str]:
    L = ["## Error injection (FAT10-MAD2)", ""]
    if ei.get("status") != "ok":
        return L + [f"**{ei.get('status')}** — {ei.get('reason', '')}", "No intercept rate was produced.", ""]
    s = ei["summary"]
    L += ["Real MD residue labels were corrupted one way at a time and run through the agent's "
          "validation path (the MD tool, then the UniProt sequence check). `passed_through` means the "
          "error was NOT detected; `inconclusive` means the check could not run and is not counted as "
          "caught. The uninjected control validated cleanly.", "",
          "| injected error | outcome | evidence |", "|---|---|---|"]
    for c in ei["cases"]:
        ev = c["evidence"]
        detail = ev.get("error") or f"{ev['n_mismatches']} mismatching residue(s) of {c['n_labels']}"
        L.append(f"| {c['id']}: {c['description']} | {c['outcome']} | {detail} |")
    L += ["", f"**Intercept rate: {s['caught']} of {s['injected']} injected errors caught "
          f"({s['intercept_rate']:.0%}); passed through: {s['passed_through']}; "
          f"inconclusive: {s['inconclusive']}.**", ""]
    return L


def write_outputs(data: dict, out_dir="results") -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if data.get("status") == "ok":
        for key in ATTACHED:
            path = out / f"{key}.json"
            if key not in data and path.exists():
                data = dict(data, **{key: json.loads(path.read_text(encoding="utf-8"))})
    (out / "benchmark.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "benchmark.md").write_text(render_markdown(data), encoding="utf-8")
