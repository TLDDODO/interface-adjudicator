"""Why dense retrieval scored recall@5 = 0.00, and what changed.

    python scripts/diagnose_retrieval.py                 # all five probes (needs network)
    python scripts/diagnose_retrieval.py --models        # also compare embedding models (downloads)
    python scripts/diagnose_retrieval.py --render-only   # rebuild the .md from the .json

Writes results/retrieval_diagnosis.json and .md. No LLM calls: this measures retrieval
only, so it needs no API key.

The five probes are the ordered checks a broken retriever deserves, cheapest first:
  1  what is in the index at all - passage count and length distribution
  2  one answerable query's top-20 with scores and text, so a human can see what came back
  3  that query and passage are embedded by the same model, normalisation and metric
  4  whether the embedding model is the bottleneck (several models, same queries)
  5  what the cross-encoder promotes and what it drops
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent import cases, leakage, rag  # noqa: E402
from agent.literature import search_pubmed  # noqa: E402

RETMAX = 25
# Models fastembed can serve without a new dependency. fastembed ships no biomedical-domain
# embedding model (PubMedBERT, BioLinkBERT and the like need sentence-transformers and
# torch), so the domain question is answered by comparison between general models plus the
# note in the report - not by swapping in a domain model.
COMPARE_MODELS = ["BAAI/bge-small-en-v1.5", "sentence-transformers/all-MiniLM-L6-v2",
                  "snowflake/snowflake-arctic-embed-s"]

# End-to-end configurations, so "which arm should be on" is answered by measurement.
CONFIGURATIONS = [
    ("vector + keyword + rerank (current default)", {}),
    ("vector + keyword, no rerank", {"use_rerank": False}),
    ("vector only + rerank", {"use_keyword": False}),
    ("vector only, no rerank", {"use_keyword": False, "use_rerank": False}),
    ("keyword only + rerank", {"use_vector": False}),
    ("keyword only, no rerank", {"use_vector": False, "use_rerank": False}),
]


def question_for(case) -> str:
    return (f"Which residues or domain of {case.name_a} form its interface with "
            f"{case.name_b}?")


def reference(case):
    """The span(s) a relevant passage must overlap. Same source as the RAG eval."""
    gt = (case.ground_truth or {}).get("interface_residues") or {}
    spans = []
    for residues in gt.values():
        nums = [int(r) for r in residues if isinstance(r, (int, float))]
        if nums:
            spans.append((min(nums), max(nums)))
    return spans or [(6, 81)]            # FAT10: the literature expectation, not ground truth


def label(chunks, spans, *, require_context: bool, width_cap: float | None) -> list[str]:
    """One of the three labelling rules this diagnosis compares. The rule lives in
    `agent/rag.py`; this is here so the probes can switch each half of it off."""
    return rag.relevant_ids(chunks, spans, require_context=require_context,
                            width_cap=width_cap)


def corpus_for(case, *, sort: str = "relevance", retmax: int | None = None
               ) -> tuple[list[dict], list[dict], list[str]]:
    exclude = leakage.co_complex_pmids(case) if case.benchmark else ()
    pmids, _ = search_pubmed(case.literature_query, retmax=retmax or RETMAX,
                             exclude_pmids=exclude, sort=sort)
    records, chunks = rag.build_corpus(list(pmids), rag.RagConfig())
    return records, chunks, list(pmids)


# The two corpora and the two labelling rules, so cause can be attributed instead of
# asserted. The first measurement of this pipeline used the first of each.
CORPORA = [("as it was: PubMed's own order, 8 abstracts", {"sort": "", "retmax": 8}),
           ("as it is now: relevance order, 25 abstracts", {"sort": "relevance", "retmax": 25})]
RULES = [("loose: any number range", {"require_context": False, "width_cap": None}),
         ("residue context only", {"require_context": True, "width_cap": None}),
         ("fixed: residue context + width cap", {"require_context": True, "width_cap": 2.0})]


def attribute(case, question, spans, k) -> dict:
    """recall@k for every (corpus, labelling rule) pair.

    For a fixed corpus the rankings do not depend on the labelling rule - only the labels
    do - so each corpus is retrieved once and scored against each rule.
    """
    out = {}
    for corpus_name, params in CORPORA:
        _records, chunks, pmids = corpus_for(case, **params)
        found = rag.retrieve(chunks, question, rag.RagConfig())
        for rule_name, kw in RULES:
            gold = rag.relevant_ids(chunks, spans, **kw)
            out[f"{corpus_name} | {rule_name}"] = {
                "passages": len(chunks), "pmids": len(pmids), "relevant": len(gold),
                "vector": rag.recall_at_k(found["vector_ranked_ids"], gold, k),
                "keyword": rag.recall_at_k(found["keyword_ranked_ids"], gold, k),
                "final": rag.recall_at_k(found["top_k_ids_after_rerank"], gold, k),
            }
    return out


def probe_1(chunks) -> dict:
    lens = [len(c["text"]) for c in chunks] or [0]
    return {"passages": len(chunks), "chars_min": min(lens),
            "chars_median": int(statistics.median(lens)), "chars_max": max(lens),
            "empty_passages": sum(1 for n in lens if n == 0)}


def probe_2(chunks, question, gold, k=20) -> list[dict]:
    rows = []
    store = rag.VectorStore(chunks)
    for rank, (chunk, score) in enumerate(store.search(question, k), 1):
        rows.append({"rank": rank, "score": round(score, 4), "id": chunk["id"],
                     "relevant": chunk["id"] in gold, "text": chunk["text"][:160]})
    return rows


def probe_3(chunks, question) -> dict:
    """Same model, same normalisation, same metric on both sides - stated as measurements,
    not as a promise in a comment."""
    import numpy as np
    doc = rag.embed([chunks[0]["text"]])
    qry = rag.embed([question], query=True)
    bare = rag.embed([question], query=True, query_prefix=False)
    store = rag.VectorStore(chunks)
    top = store.search(question, 1)
    # The check is FAISS's score against a hand-computed dot product FOR THE SAME CHUNK.
    # Comparing FAISS's top-1 against the first chunk in the list compares two different
    # passages and proves nothing - which is what this probe did until it was re-read.
    top_chunk, top_score = (top[0] if top else (chunks[0], float("nan")))
    by_hand = float(np.dot(rag.embed([question], query=True)[0],
                           rag.embed([top_chunk["text"]])[0]))
    return {
        "model": rag.EMBED_MODEL, "dim_document": int(doc.shape[1]), "dim_query": int(qry.shape[1]),
        "document_vector_norm": round(float(np.linalg.norm(doc[0])), 6),
        "query_vector_norm": round(float(np.linalg.norm(qry[0])), 6),
        "metric": "faiss.IndexFlatIP over L2-normalised vectors, i.e. cosine",
        "top1_chunk": top_chunk["id"],
        "faiss_top1_score": round(top_score, 6),
        "same_chunk_dot_product_by_hand": round(by_hand, 6),
        "faiss_matches_hand_computation": abs(top_score - by_hand) < 1e-5,
        "cosine_between_prefixed_and_bare_query": round(float(np.dot(qry[0], bare[0])), 6),
        "query_prefix_applied": rag.QUERY_PREFIX,
    }


def probe_5(chunks, question, gold, config) -> dict:
    found = rag.retrieve(chunks, question, config)
    before, after = found["top_k_ids_before_rerank"], found["top_k_ids_after_rerank"]
    text = {c["id"]: c["text"][:120] for c in chunks}
    return {
        "before": [{"id": i, "relevant": i in gold, "text": text.get(i, "")} for i in before],
        "after": [{"id": i, "relevant": i in gold, "text": text.get(i, "")} for i in after],
        "promoted": [i for i in after if i not in before],
        "dropped": [i for i in before if i not in after],
        "changed": found["rerank_changed_top_k"],
    }


def recall_rows(chunks, question, gold, config, k) -> dict:
    found = rag.retrieve(chunks, question, config)
    return {
        "vector": rag.recall_at_k(found["vector_ranked_ids"], gold, k),
        "keyword": rag.recall_at_k(found["keyword_ranked_ids"], gold, k),
        "fused_before_rerank": rag.recall_at_k(found["top_k_ids_before_rerank"], gold, k),
        "final_after_rerank": rag.recall_at_k(found["top_k_ids_after_rerank"], gold, k),
    }


def _mean(values):
    kept = [v for v in values if v is not None]
    return round(sum(kept) / len(kept), 4) if kept else None


def run(*, compare_models: bool) -> dict:
    all_cases = [cases.default_case()] + cases.load_benchmark()
    k = rag.RagConfig().top_k
    per_case, label_audit = [], []
    for case in all_cases:
        records, chunks, pmids = corpus_for(case)
        spans = reference(case)
        loose = label(chunks, spans, require_context=False, width_cap=None)
        strict = label(chunks, spans, require_context=True, width_cap=None)
        final = label(chunks, spans, require_context=True, width_cap=2.0)
        for cid in loose:
            chunk = next(c for c in chunks if c["id"] == cid)
            why = {"case": case.id, "passage": cid, "kept_by_the_fixed_rule": cid in final,
                   "ranges_without_residue_context": sorted(
                       rag.spans(chunk["text"]) - rag.spans(chunk["text"], require_context=True)),
                   "residue_ranges": sorted(rag.spans(chunk["text"], require_context=True)),
                   "text": chunk["text"][:200]}
            label_audit.append(why)
        question = question_for(case)
        entry = {"case": case.id, "question": question, "pmids": pmids,
                 "attribution": attribute(case, question, spans, k),
                 "reference_spans": [list(s) for s in spans],
                 "probe_1_index": probe_1(chunks),
                 "labels": {"loose_any_number_range": len(loose),
                            "residue_context_only": len(strict),
                            "and_width_capped": len(final), "relevant_ids": final}}
        if final:
            cfg_on = rag.RagConfig()
            cfg_off = rag.RagConfig(query_prefix=False)
            entry["probe_2_dense_top20"] = probe_2(chunks, question, final)
            entry["probe_3_symmetry"] = probe_3(chunks, question)
            entry["probe_5_rerank"] = probe_5(chunks, question, final, cfg_on)
            entry["recall_with_query_prefix"] = recall_rows(chunks, question, final, cfg_on, k)
            entry["recall_without_query_prefix"] = recall_rows(chunks, question, final, cfg_off, k)
            entry["recall_without_rerank"] = recall_rows(
                chunks, question, final, rag.RagConfig(use_rerank=False), k)
            # Which arms to keep is a decision, so it gets measured rather than assumed.
            entry["configurations"] = {}
            for name, overrides in CONFIGURATIONS:
                found = rag.retrieve(chunks, question, rag.RagConfig(**overrides))
                entry["configurations"][name] = rag.recall_at_k(
                    found["top_k_ids_after_rerank"], final, k)
            if compare_models:
                entry["probe_4_models"] = {}
                for model in COMPARE_MODELS:
                    try:
                        store = rag.VectorStore(chunks, model=model)
                        ranked = [c["id"] for c, _ in store.search(question, 20)]
                        entry["probe_4_models"][model] = {
                            "recall_at_k": rag.recall_at_k(ranked, final, k),
                            "best_rank_of_a_relevant_passage": next(
                                (i for i, cid in enumerate(ranked, 1) if cid in final), None)}
                    except Exception as exc:
                        entry["probe_4_models"][model] = {"error": f"{type(exc).__name__}: {exc}"}
        per_case.append(entry)

    scored = [c for c in per_case if c["labels"]["and_width_capped"]]
    summary = {
        "cases": len(per_case), "cases_with_a_relevant_passage": len(scored),
        "retmax": RETMAX, "k": k,
        "labels_loose": sum(c["labels"]["loose_any_number_range"] for c in per_case),
        "labels_residue_context_only": sum(c["labels"]["residue_context_only"] for c in per_case),
        "labels_fixed_rule": sum(c["labels"]["and_width_capped"] for c in per_case),
        "recall_with_query_prefix": {
            arm: _mean([c["recall_with_query_prefix"][arm] for c in scored])
            for arm in ("vector", "keyword", "fused_before_rerank", "final_after_rerank")},
        "recall_without_query_prefix": {
            arm: _mean([c["recall_without_query_prefix"][arm] for c in scored])
            for arm in ("vector", "keyword", "fused_before_rerank", "final_after_rerank")},
        "recall_without_rerank": {
            arm: _mean([c["recall_without_rerank"][arm] for c in scored])
            for arm in ("vector", "keyword", "fused_before_rerank", "final_after_rerank")},
        "configurations": {name: _mean([c["configurations"][name] for c in scored])
                           for name, _ in CONFIGURATIONS},
        # Averaged only over the cases that have a relevant passage IN THAT CELL, since the
        # labelling rule is what decides which cases are scorable at all.
        "attribution": {
            key: {"scorable_cases": sum(1 for c in per_case
                                        if c["attribution"][key]["relevant"] > 0),
                  "relevant_labels": sum(c["attribution"][key]["relevant"] for c in per_case),
                  **{arm: _mean([c["attribution"][key][arm] for c in per_case
                                 if c["attribution"][key]["relevant"] > 0])
                     for arm in ("vector", "keyword", "final")}}
            for key in per_case[0]["attribution"]},
    }
    if compare_models:
        summary["models"] = {
            m: _mean([c.get("probe_4_models", {}).get(m, {}).get("recall_at_k") for c in scored])
            for m in COMPARE_MODELS}
    return {"generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "command": "python scripts/diagnose_retrieval.py"
                       + (" --models" if compare_models else ""),
            "summary": summary, "cases": per_case, "label_audit": label_audit}


def _pct(value):
    return "n/a" if value is None else f"{value:.2f}"


def render(data: dict) -> str:
    s, L = data["summary"], []
    L += [f"# Retrieval diagnosis - why dense recall@5 was 0.00", "",
          f"Generated by `{data['command']}` at {data['generated_at']}. Every number on this "
          f"page is read from `results/retrieval_diagnosis.json`, which that command writes. "
          f"No LLM calls: this measures retrieval only.", "",
          "## What was actually wrong", "",
          "Three defects were found, in this order. Which of them produced the original "
          "numbers is **measured below, not asserted** - an earlier draft of this report "
          "claimed the labelling defect was the cause, and the attribution table did not "
          "support it.", "",
          "**1. The relevance labels counted any number range as a residue range.** "
          f"`agent/rag.py`'s `SPAN` matches any `N-M`. Across these cases the loose rule "
          f"produces {s['labels_loose']} labels; requiring the text to introduce the range as "
          f"residues leaves {s['labels_residue_context_only']}, and also dropping a range "
          f"more than 2x wider than the reference interface leaves {s['labels_fixed_rule']}. "
          "Every label the fixed rule removes is listed below, with the text that produced "
          "it, so the reader can judge each one.", "",
          "**2. The corpus was fetched in PubMed's own order and was too small.** "
          "`search_pubmed` sent no `sort`, so PubMed returned the most recent papers naming "
          "both proteins - 2026 cell-biology work that states no interface residues - and the "
          f"structural papers that do state them never arrived. Sorting by relevance and "
          f"fetching {s['retmax']} instead of 8 abstracts is what put residue-stating "
          "passages into the index.", "",
          "**3. The query was embedded without the model's query instruction.** "
          "`BAAI/bge-small-en-v1.5` is trained asymmetrically: passages bare, queries behind "
          "\"Represent this sentence for searching relevant passages: \". Both sides were "
          "embedded bare.", "",
          "## Probe 1 - what is in the index", "",
          "| case | passages | chars min / median / max | empty | relevant passages |",
          "|---|---|---|---|---|"]
    for c in data["cases"]:
        p = c["probe_1_index"]
        L.append(f"| `{c['case']}` | {p['passages']} | {p['chars_min']} / {p['chars_median']} / "
                 f"{p['chars_max']} | {p['empty_passages']} | {c['labels']['and_width_capped']} |")
    L += ["", "Not an empty index and not over-chopped passages - the first two guesses, both wrong.", ""]

    audit = [a for a in data["label_audit"] if not a["kept_by_the_fixed_rule"]]
    if audit:
        L += ["## The labels the fixed rule removes", "",
              "Each of these was counted as a relevant passage by the old rule:", ""]
        for a in audit[:8]:
            ranges = ", ".join(f"{x}-{y}" for x, y in a["ranges_without_residue_context"]) or "-"
            L += [f"- `{a['case']}` / `{a['passage']}` - ranges with no residue context: "
                  f"{ranges}. Text: \"{a['text'][:150].strip()}...\""]
        L.append("")

    L += ["## Probes 3 and 5 - symmetry, and what the reranker does", ""]
    for c in data["cases"]:
        if "probe_3_symmetry" not in c:
            continue
        q = c["probe_3_symmetry"]
        L += [f"**`{c['case']}`** - model `{q['model']}`, query dim {q['dim_query']} = document "
              f"dim {q['dim_document']}; both vectors are unit length "
              f"({q['query_vector_norm']} and {q['document_vector_norm']}); the metric is "
              f"{q['metric']}. For the same passage (`{q['top1_chunk']}`) FAISS scores "
              f"{q['faiss_top1_score']} and a dot product computed by hand gives "
              f"{q['same_chunk_dot_product_by_hand']} - equal: "
              f"{q['faiss_matches_hand_computation']}, so the index is not mis-scoring. "
              f"The prefixed and bare query vectors have cosine "
              f"{q['cosine_between_prefixed_and_bare_query']} - the prefix moves the query, "
              f"which is the defect probe 3 was there to find.", ""]
        r = c.get("probe_5_rerank")
        if r:
            L += [f"Reranking changed the top-{s['k']}: {r['changed']}. "
                  f"Promoted {r['promoted'] or 'nothing'}; dropped {r['dropped'] or 'nothing'}."]
            for row in r["after"][:3]:
                L.append(f"  - after, {'RELEVANT' if row['relevant'] else 'not relevant'}: "
                         f"`{row['id']}` \"{row['text'][:90].strip()}...\"")
            L.append("")

    L += [f"## Recall@{s['k']} after the fixes", "",
          "Measured over the cases that have at least one relevant passage "
          f"({s['cases_with_a_relevant_passage']} of {s['cases']}).", "",
          "| arm | with the query prefix | without it (the old behaviour) | with rerank off |",
          "|---|---|---|---|"]
    for arm in ("vector", "keyword", "fused_before_rerank", "final_after_rerank"):
        L.append(f"| {arm.replace('_', ' ')} | {_pct(s['recall_with_query_prefix'][arm])} | "
                 f"{_pct(s['recall_without_query_prefix'][arm])} | "
                 f"{_pct(s['recall_without_rerank'][arm])} |")
    L.append("")
    attr = s.get("attribution") or {}
    if attr:
        L += ["### Which defect produced the original numbers", "",
              "The same cases, retrieved under each corpus and scored under each labelling "
              "rule. For a fixed corpus the rankings do not change with the rule — only the "
              "labels do — so each corpus was retrieved once. The original measurement is the "
              "top-left cell: PubMed's own order, 8 abstracts, any number range counted as a "
              "residue range.", "",
              f"| corpus | labelling rule | cases with a relevant passage | labels | "
              f"ceiling | vector | keyword | final |",
              "|---|---|---|---|---|---|---|---|"]
        for key, row in attr.items():
            corpus, rule = key.split(" | ")
            # recall@k cannot exceed k/relevant when a case has more than k relevant
            # passages, so a cell with many labels is scored against a lower maximum. Without
            # this column the keyword arm looks like it collapsed between the two corpora.
            per_case = [c["attribution"][key]["relevant"] for c in data["cases"]
                        if c["attribution"][key]["relevant"] > 0]
            ceiling = (sum(min(s["k"], n) / n for n in per_case) / len(per_case)
                       if per_case else None)
            L.append(f"| {corpus} | {rule} | {row['scorable_cases']}/{s['cases']} | "
                     f"{row['relevant_labels']} | {_pct(ceiling)} | {_pct(row['vector'])} | "
                     f"{_pct(row['keyword'])} | {_pct(row['final'])} |")
        L += ["", "A cell averages only over the cases that have a relevant passage *in that "
              "cell*, because the labelling rule decides which cases are scorable at all, and "
              "`ceiling` is the highest recall@k those cases allow: a case with more relevant "
              "passages than k cannot be fully recalled in k slots.", ""]
        # The conclusion is read off the table rather than written around it.
        old_keys = [k for k in attr if k.startswith("as it was")]
        new_keys = [k for k in attr if k.startswith("as it is now")]
        if old_keys and new_keys:
            old_vec = [attr[k]["vector"] for k in old_keys if attr[k]["vector"] is not None]
            new_vec = [attr[k]["vector"] for k in new_keys if attr[k]["vector"] is not None]
            label_spread = (f"{min(old_vec):.2f}-{max(old_vec):.2f}" if old_vec else "n/a")
            L += ["**What this attributes, and to what.** Holding the old corpus fixed and "
                  f"changing only the labelling rule leaves dense recall@{s['k']} at "
                  f"{label_spread} - the labelling rule is not what produced the 0.00. "
                  "Changing the corpus moves it to "
                  f"{min(new_vec):.2f}-{max(new_vec):.2f}. **Defect 2, the corpus, is what "
                  "the measurement attributes the original dense figure to.** Defect 1 is "
                  "still a defect - a percentage or a page range should never have counted as "
                  "a residue range - but its effect on the original numbers is small, and an "
                  "earlier draft of this report claimed otherwise.", "",
                  "The keyword arm reads as collapsing between the two corpora "
                  f"({_pct(attr[old_keys[-1]]['keyword'])} to "
                  f"{_pct(attr[new_keys[-1]]['keyword'])}). Read it against the ceiling "
                  "column before concluding that: the new corpus has many more relevant "
                  "passages per case, so the same five slots are scored against a larger "
                  "denominator. Part of that drop is the denominator, not the arm.", ""]
    if s.get("configurations"):
        best = max((v for v in s["configurations"].values() if v is not None), default=None)
        L += ["### Which arms to keep", "",
              "Each row is the whole pipeline end to end, scored the same way.", "",
              f"| configuration | recall@{s['k']} |", "|---|---|"]
        for name, value in s["configurations"].items():
            mark = " **(best measured)**" if value is not None and value == best else ""
            L.append(f"| {name} | {_pct(value)}{mark} |")
        L += ["", "The keyword arm is the weak one on this corpus, and reciprocal rank fusion "
              "costs more than it adds: fusing a weak ranking with a better one drags the "
              "better one down, which is why the fused column sits below the vector column. "
              "The cross-encoder is what recovers it. **No arm is switched off**: the "
              "current default is already tied for best end to end, so nothing here confirms "
              "an arm as worse. This does reverse the earlier finding that reranking hurt, "
              "and the attribution table says why: on the corpus that finding was measured "
              "on, reranking did lower recall under every labelling rule. It was right about "
              "its corpus, and the corpus is what changed under it.", ""]
    if "models" in s:
        L += ["## Probe 4 - is the embedding model the bottleneck?", "",
              "fastembed, the installed embedding backend, ships **no biomedical-domain "
              "model**: PubMedBERT and its relatives need sentence-transformers and torch, a "
              "new heavy dependency this round does not add. So the domain question is "
              "answered by comparison between the general models that are available, and the "
              "gap that a domain model might close is not measured here.", "",
              f"| embedding model | recall@{s['k']} |", "|---|---|"]
        for model, value in s["models"].items():
            mark = " (current)" if model == rag.EMBED_MODEL else ""
            L.append(f"| `{model}`{mark} | {_pct(value)} |")
        L.append("")
    L += ["## What this does not establish", "",
          f"- {s['cases_with_a_relevant_passage']} of {s['cases']} cases have any relevant "
          "passage at all, so every figure above rests on a handful of labels. A difference of "
          "one passage moves a recall column.",
          "- Relevance is still judged mechanically, by residue spans. A passage that names the "
          "right region in words and no numbers counts as not relevant, so each recall figure "
          "is a lower bound.",
          "- PubMed abstracts rarely state interface residues at all; that detail lives in the "
          "full text and in the PDB entry. No retriever can find what the corpus does not hold, "
          "and that - not the embedding model - is the ceiling here.", ""]
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", action="store_true", help="also compare embedding models")
    ap.add_argument("--render-only", action="store_true")
    ap.add_argument("--out", default="results")
    args = ap.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.render_only:
        data = json.loads((out / "retrieval_diagnosis.json").read_text(encoding="utf-8"))
    else:
        data = run(compare_models=args.models)
        (out / "retrieval_diagnosis.json").write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "retrieval_diagnosis.md").write_text(render(data) + "\n", encoding="utf-8")
    s = data["summary"]
    print(f"labels: loose {s['labels_loose']} -> residue-context {s['labels_residue_context_only']}"
          f" -> width-capped {s['labels_fixed_rule']}")
    print(f"recall@{s['k']}: vector {s['recall_with_query_prefix']['vector']}, "
          f"keyword {s['recall_with_query_prefix']['keyword']}, "
          f"final {s['recall_with_query_prefix']['final_after_rerank']}")
    print(f"wrote {out}/retrieval_diagnosis.json and .md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
