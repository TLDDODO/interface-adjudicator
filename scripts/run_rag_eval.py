"""Measure each stage of the retrieval pipeline (T7), one stage at a time.

    DEEPSEEK_API_KEY=... python scripts/run_rag_eval.py
    python scripts/run_rag_eval.py --render-only      # re-render the .md from the .json
    python scripts/run_rag_eval.py --generate full,no_rerank   # which ablations also generate

Writes results/rag_metrics.json and results/rag_metrics.md.

How relevance is defined, without any hand labelling
----------------------------------------------------
A passage is RELEVANT to a question when it states a residue span that overlaps the
reference interface for that pair. The reference comes from a committed file, never from
reading the abstracts:
  * benchmark pairs  -> the ground-truth interface residues recorded for the case (from
                        PDBe, via docs/benchmark_evidence/evidence.json)
  * FAT10-MAD2       -> the literature expectation UBL1 6-81, which is what the repository
                        already cites; it is an expectation, not ground truth, and is
                        labelled that way in the report.
This is a narrow definition on purpose: it is computable and cannot be nudged. A passage
that describes the right region in words without giving numbers counts as not relevant, so
the recall figures below are a LOWER BOUND on what retrieval actually found.

Leakage: for a benchmark pair the PMIDs of the papers reporting the pair's own complex are
removed before anything is indexed, exactly as agent/tools.py does it.
"""
import argparse
import json
import os
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from agent import cases as cases_mod  # noqa: E402
from agent import leakage, net, rag  # noqa: E402
from agent.literature import search_pubmed  # noqa: E402
from agent.llm_client import MODEL  # noqa: E402

FAT10_EXPECTATION = (6, 81)           # UBL1, the literature expectation (not ground truth)
RETMAX = 25                           # see results/retrieval_diagnosis.md, defect 2

# One ablation per stage, so each stage has its own number.
ABLATIONS = [
    ("full", {}),
    ("no_cleaning", {"clean": False}),
    ("keyword_only", {"use_vector": False}),
    ("vector_only", {"use_keyword": False}),
    ("no_rerank", {"use_rerank": False}),
    ("small_chunks", {"chunk_size": 300, "chunk_overlap": 60}),
]


def reference_spans(case) -> tuple[list[tuple[int, int]], str]:
    """The span(s) a relevant passage must overlap, and where they came from."""
    gt = (case.ground_truth or {}).get("interface_residues") or {}
    spans, parts = [], []
    for acc, residues in gt.items():
        nums = [int(r) for r in residues if isinstance(r, (int, float))]
        if nums:
            spans.append((min(nums), max(nums)))
            parts.append(f"{acc} {min(nums)}-{max(nums)}")
    if spans:
        return spans, f"benchmark ground truth ({'; '.join(parts)}) from {gt and case.ground_truth.get('source')}"
    return [FAT10_EXPECTATION], ("literature expectation UBL1 6-81 (an expectation, not "
                                 "ground truth; no experimental FAT10-MAD2 complex exists)")


def relevant_ids(chunks, spans) -> list[str]:
    """Passages stating a residue span that overlaps a reference span. The rule itself lives
    in `agent/rag.py` so this script and `scripts/diagnose_retrieval.py` cannot drift."""
    return rag.relevant_ids(chunks, spans)


def build_question(case) -> dict:
    """Fetch the corpus for one pair, with the pair's own complex papers filtered out."""
    exclude = leakage.co_complex_pmids(case) if case.benchmark else ()
    # 25, not 8: with 8 the relevance-sorted corpus still held almost no passage stating a
    # residue span, which is defect 2 in results/retrieval_diagnosis.md.
    pmids, _ = search_pubmed(case.literature_query, retmax=RETMAX, exclude_pmids=exclude)
    spans, source = reference_spans(case)
    return {"case": case.id, "question": f"Which residues or domain of {case.name_a} form its "
                                         f"interface with {case.name_b}?",
            "pmids": list(pmids), "n_excluded_pmids": len(exclude),
            "reference_spans": [list(s) for s in spans], "reference_source": source}


def evaluate(questions, generate_for, client=None) -> dict:
    runs = []
    for name, overrides in ABLATIONS:
        config = rag.RagConfig(**overrides)
        per_question = []
        for q in questions:
            try:
                _records, chunks = rag.build_corpus(q["pmids"], config)
            except net.UpstreamUnavailable as exc:
                per_question.append({"case": q["case"], "status": "pending",
                                     "reason": exc.last_error})
                continue
            # Was referenced below but never computed: the live path of this script has
            # raised NameError since the fingerprint was added, so only --render-only ran.
            fingerprint = rag.corpus_fingerprint(chunks)
            spans = [tuple(s) for s in q["reference_spans"]]
            gold = relevant_ids(chunks, spans)
            found = rag.retrieve(chunks, q["question"], config)
            k = config.top_k
            row = {
                "case": q["case"], "status": "ok", "n_chunks": len(chunks),
                # Which corpus this question actually saw. Two runs with the same fingerprint
                # read the same passages; a changed one explains a score that moved.
                "corpus_fingerprint": fingerprint,
                "n_relevant_passages": len(gold),
                "recall_vector": rag.recall_at_k(found["vector_ranked_ids"], gold, k),
                "recall_keyword": rag.recall_at_k(found["keyword_ranked_ids"], gold, k),
                "recall_fused_before_rerank": rag.recall_at_k(found["top_k_ids_before_rerank"], gold, k),
                "recall_after_rerank": rag.recall_at_k(found["top_k_ids_after_rerank"], gold, k),
                "rerank_changed_top_k": found["rerank_changed_top_k"],
                "stages": found["stages"], "notes": found["notes"],
            }
            if name in generate_for:
                answer = rag.answer_question(q["question"], chunks, config, client=client)
                g = answer.get("grounding") or {}
                row["generation"] = {
                    "status": answer.get("status"),
                    "region": (answer.get("answer") or {}).get("region"),
                    "domain": (answer.get("answer") or {}).get("domain"),
                    "intrinsic_hallucination": g.get("intrinsic_hallucination"),
                    "extrinsic_hallucination": g.get("extrinsic_hallucination"),
                    "unsupported_citations": (g.get("citations") or {}).get("unsupported_citations"),
                    "all_citations_verified": (g.get("citations") or {}).get("all_citations_verified"),
                    # The spans themselves, not just the verdict: a flag says an answer was
                    # unsupported, these say whether it invented a region or moved a
                    # retrieved one by a residue, which are not the same failure.
                    "answer_spans": [list(x) for x in (g.get("answer_spans") or [])],
                    "retrieved_spans": [list(x) for x in (g.get("retrieved_spans") or [])],
                    "extrinsic_spans": [list(x) for x in (g.get("extrinsic_spans") or [])],
                }
            per_question.append(row)
        runs.append({"ablation": name, "config": config.as_dict(),
                     "per_question": per_question, "summary": summarise(per_question)})
    return {"runs": runs}


def _mean(values):
    vals = [v for v in values if v is not None]
    return round(statistics.mean(vals), 4) if vals else None


def summarise(rows) -> dict:
    ok = [r for r in rows if r.get("status") == "ok"]
    scored = [r for r in ok if r["n_relevant_passages"] > 0]
    gen = [r["generation"] for r in ok if "generation" in r]
    out = {
        "questions": len(rows), "questions_with_a_relevant_passage": len(scored),
        "recall_vector": _mean(r["recall_vector"] for r in scored),
        "recall_keyword": _mean(r["recall_keyword"] for r in scored),
        "recall_fused_before_rerank": _mean(r["recall_fused_before_rerank"] for r in scored),
        "recall_after_rerank": _mean(r["recall_after_rerank"] for r in scored),
        "rerank_changed_top_k": sum(1 for r in ok if r["rerank_changed_top_k"]),
    }
    if gen:
        out["generated"] = len(gen)
        out["answers_naming_a_residue_span"] = sum(1 for g in gen if (g.get("region") or "").strip())
        out["intrinsic_hallucination_rate"] = round(
            sum(1 for g in gen if g["intrinsic_hallucination"]) / len(gen), 4)
        out["extrinsic_hallucination_rate"] = round(
            sum(1 for g in gen if g["extrinsic_hallucination"]) / len(gen), 4)
        out["citations_verified_rate"] = round(
            sum(1 for g in gen if g["all_citations_verified"]) / len(gen), 4)
    return out


def render(data: dict) -> str:
    if data.get("status") != "ok":
        return f"# RAG metrics\n\nNo measurement: {data.get('reason')}\n"
    L = ["# RAG pipeline metrics", "",
         f"Generated by `python scripts/run_rag_eval.py` at {data['generated_at']}. "
         f"Model `{data['model']}`, embeddings `{rag.EMBED_MODEL}`, reranker "
         f"`{rag.RERANK_MODEL}`. Every number is produced by that script; none is typed by "
         "hand.", "",
         "## What is being measured", "",
         "A passage counts as **relevant** when it states a residue span overlapping the "
         "reference interface for that pair, where the reference comes from a committed file "
         "(the benchmark ground truth from PDBe, or for FAT10–MAD2 the cited UBL1 6–81 "
         "expectation). A passage that describes the right region in words without numbers "
         "counts as *not* relevant, so every recall figure here is a **lower bound**.", "",
         "Questions and their corpora:", "",
         "| case | PMIDs indexed | PMIDs withheld by the leak filter | reference |",
         "|---|---|---|---|"]
    for q in data["questions"]:
        L.append(f"| `{q['case']}` | {len(q['pmids'])} | {q['n_excluded_pmids']} | "
                 f"{q['reference_source']} |")
    L += ["", "## Each stage, switched on and off", "",
          "| configuration | questions scored | recall@k vector | recall@k keyword | "
          "recall@k fused | recall@k after rerank | top-k changed by rerank |",
          "|---|---|---|---|---|---|---|"]
    fmt = lambda v: "n/a" if v is None else f"{v:.2f}"

    def arm(run, key, value):
        """An arm that was switched off reads `off`, never a measured 0.00."""
        return "off" if (run.get("config") or {}).get(key) is False else fmt(value)

    for run in data["runs"]:
        s = run["summary"]
        L.append(f"| `{run['ablation']}` | {s['questions_with_a_relevant_passage']}/"
                 f"{s['questions']} | {arm(run, 'use_vector', s['recall_vector'])} | "
                 f"{arm(run, 'use_keyword', s['recall_keyword'])} | "
                 f"{fmt(s['recall_fused_before_rerank'])} | "
                 f"{arm(run, 'use_rerank', s['recall_after_rerank'])} | "
                 f"{s['rerank_changed_top_k']}/{s['questions']} |")
    gen_runs = [r for r in data["runs"] if "intrinsic_hallucination_rate" in r["summary"]]
    if gen_runs:
        L += ["", "## Hallucination, measured as two separate things", "",
              "*Intrinsic*: the answer names a residue span that the passages it cites do not "
              "state, while some other retrieved passage does — the source was there and was "
              "contradicted. *Extrinsic*: the answer names a span no retrieved passage states "
              "at all, or cites a PMID it was never given. Both are measured on residue spans "
              "and citations only; prose that misdescribes a passage without naming a "
              "different span is not caught (see `docs/rag_pipeline.md`).", "",
              "| configuration | answers | named a residue span | intrinsic | extrinsic | "
              "all citations verified |",
              "|---|---|---|---|---|---|"]
        for run in gen_runs:
            s = run["summary"]
            L.append(f"| `{run['ablation']}` | {s['generated']} | "
                     f"{s.get('answers_naming_a_residue_span', '?')}/{s['generated']} | "
                     f"{s['intrinsic_hallucination_rate']:.0%} | "
                     f"{s['extrinsic_hallucination_rate']:.0%} | "
                     f"{s['citations_verified_rate']:.0%} |")
        named = sum(r["summary"].get("answers_naming_a_residue_span", 0) for r in gen_runs)
        total = sum(r["summary"]["generated"] for r in gen_runs)
        if named == 0:
            L += ["", f"**Read the two rates with this in mind: none of the {total} answers "
                      "named a residue span at all** - each one reported a domain in words, or "
                      "said the passages gave no numbers. The hallucination check is span-based, "
                      "so it had nothing to contradict. What the 0% means here is that nothing "
                      "was invented, not that a span-level claim survived checking; and the "
                      "verified-citation figure is the part of the row that was genuinely "
                      "exercised."]
        elif named < total:
            L += ["", f"Only {named} of the {total} answers named a residue span; the span-based "
                      "hallucination check had nothing to test in the rest."]
    L += ["", "Reproduce: `DEEPSEEK_API_KEY=... python scripts/run_rag_eval.py`. "
              "The pipeline and what each stage is for: "
              "[`docs/rag_pipeline.md`](../docs/rag_pipeline.md)."]
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--generate", default="full,keyword_only,no_rerank",
                    help="comma-separated ablations to run generation for (costs LLM calls)")
    ap.add_argument("--out", default="results")
    ap.add_argument("--render-only", action="store_true",
                    help="re-render the .md from the committed .json, measuring nothing")
    args = ap.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    if args.render_only:
        # Re-render the report from the measurement already on disk. Nothing is measured and
        # no number changes; this exists so a presentation fix cannot quietly become a
        # re-measurement with different numbers.
        data = json.loads((out / "rag_metrics.json").read_text(encoding="utf-8"))
        # summarise() is a pure function of the per-question records already in the file, so
        # recomputing it here is arithmetic on an existing measurement, not a new one. This
        # is what lets a summary field be added without paying for another live run.
        for run in data.get("runs", []):
            run["summary"] = summarise(run["per_question"])
        (out / "rag_metrics.json").write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        (out / "rag_metrics.md").write_text(render(data), encoding="utf-8")
        print(f"re-rendered {out}/rag_metrics.md and recomputed the summaries from the "
              "recorded per-question results (nothing was measured again)")
        return 0

    generate_for = {x.strip() for x in args.generate.split(",") if x.strip()}
    if generate_for and not os.environ.get("DEEPSEEK_API_KEY"):
        print("no DEEPSEEK_API_KEY: measuring retrieval only, no generation")
        generate_for = set()

    all_cases = [cases_mod.default_case()] + cases_mod.load_benchmark()
    questions = []
    for case in all_cases:
        try:
            questions.append(build_question(case))
        except Exception as exc:
            print(f"  {case.id}: corpus unavailable ({type(exc).__name__})")
    if not questions:
        data = {"status": "BLOCKED", "reason": "no corpus could be fetched from PubMed"}
    else:
        data = {"status": "ok",
                "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "model": MODEL, "embedding_model": rag.EMBED_MODEL,
                "rerank_model": rag.RERANK_MODEL, "backends": rag.available(),
                "questions": questions, "generation_ablations": sorted(generate_for),
                **evaluate(questions, generate_for)}
    (out / "rag_metrics.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                                          encoding="utf-8")
    (out / "rag_metrics.md").write_text(render(data), encoding="utf-8")
    print(f"wrote {out}/rag_metrics.json and rag_metrics.md")
    for run in data.get("runs", []):
        print(f"  {run['ablation']:14s} {run['summary']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
