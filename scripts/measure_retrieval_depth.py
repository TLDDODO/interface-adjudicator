"""Measure dense recall by depth, and what the cross-encoder does with pools of each size.

Offline: reads results/corpus_cache.json, which holds every chunk and every relevance label.
No PubMed call and no LLM. The reranker is a local cross-encoder.

    python scripts/measure_retrieval_depth.py                 # writes results/retrieval_depth.{json,md}
    python scripts/measure_retrieval_depth.py --pools 20 50 100

Two cases in the cache have no relevant passage at all (fat10_mad2, b2cl1_bak); recall is
undefined for them and they are excluded, which is why the published tables say 4/6 scored.
A top-k also cannot hold more relevant passages than it has slots, so the ceiling is reported
next to the numbers rather than left implicit.
"""
from __future__ import annotations
import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("RAG_RERANK_CACHE", "/tmp/rag_rerank_cache")

from agent import rag  # noqa: E402

DEPTHS = (5, 10, 20, 50, 100)
POOLS = (20, 50, 100)
TOP_KS = (5, 10, 20, 30)
SWEEP_POOL = 50          # r@50 = 0.917: the pool is not the constraint, the cut is


def _recall(ranked_ids: list[str], relevant: set[str], k: int) -> float:
    return len(relevant & set(ranked_ids[:k])) / len(relevant)


def measure(cache: dict, pools=POOLS, depths=DEPTHS, top_k: int | None = None) -> dict:
    cfg = rag.RagConfig()
    k = top_k or cfg.top_k
    cases, skipped = [], []
    for cid, c in cache["cases"].items():
        relevant = set(c["relevant_ids"])
        if not relevant:
            skipped.append({"case": cid, "n_chunks": len(c["chunks"]), "why":
                            "no passage in this corpus states a span overlapping the reference"})
            continue
        chunks, question = c["chunks"], c["question"]
        store = rag.VectorStore(chunks, model=cfg.embed_model, query_prefix=cfg.query_prefix)
        dense = [ch["id"] for ch, _ in store.search(question, len(chunks))]
        by_id = {ch["id"]: ch for ch in chunks}
        row = {"case": cid, "n_chunks": len(chunks), "n_relevant": len(relevant),
               "ranks_of_relevant": sorted(dense.index(i) + 1 for i in relevant if i in dense),
               "dense": {f"r@{d}": round(_recall(dense, relevant, d), 4) for d in depths},
               "reranked": {}}
        for pool in pools:
            # Keyed by the pool that was ASKED for, not the one used: a corpus smaller than the
            # pool would otherwise land under a different key and the means would not line up.
            used = min(pool, len(chunks))
            cand = [by_id[i] for i in dense[:used]]
            top = [ch["id"] for ch, _ in rag.rerank(question, cand, k,
                                                   model=cfg.rerank_model)]
            row["reranked"][str(pool)] = {
                "pool_requested": pool, "pool_used": used,
                "recall_in_pool": round(_recall(dense, relevant, used), 4),
                f"recall@{k}_after_rerank": round(_recall(top, relevant, k), 4),
                f"recall@{k}_pool_unreranked": round(_recall(dense, relevant, k), 4),
                "changed_top_k": top != dense[:k],
            }
        cases.append(row)

    def mean(fn):
        return round(sum(fn(r) for r in cases) / len(cases), 4) if cases else None

    ceiling = mean(lambda r: min(1.0, k / r["n_relevant"]))
    return {
        "corpus_cache_built_at": cache.get("built_at"),
        "embed_model": cfg.embed_model, "rerank_model": cfg.rerank_model,
        "top_k": k, "config_candidates": cfg.candidates,
        "n_cases_scored": len(cases), "n_cases_total": len(cache["cases"]),
        "skipped": skipped, "cases": cases,
        "ceiling_recall_at_k": ceiling,
        "dense_mean": {f"r@{d}": mean(lambda r, d=d: r["dense"][f"r@{d}"]) for d in depths},
        "reranked_mean": {
            str(p): {
                "recall_in_pool": mean(lambda r, p=p: r["reranked"][str(p)]["recall_in_pool"]),
                "after_rerank": mean(
                    lambda r, p=p: r["reranked"][str(p)][f"recall@{k}_after_rerank"]),
                "pool_unreranked": mean(
                    lambda r, p=p: r["reranked"][str(p)][f"recall@{k}_pool_unreranked"]),
                "changed_top_k": sum(r["reranked"][str(p)]["changed_top_k"] for r in cases),
            } for p in pools},
    }


def sweep_top_k(cache: dict, pool: int = SWEEP_POOL, top_ks=TOP_KS) -> dict:
    """Recall at several top-k cuts, with the candidate pool held fixed.

    The point of holding the pool fixed: the relevant passages sit at ranks 8-64 and a top-50
    pool already holds 0.917 of them, so anything this sweep shows is the cut, not the search.
    """
    cfg = rag.RagConfig()
    rows, skipped = [], []
    for cid, c in cache["cases"].items():
        relevant = set(c["relevant_ids"])
        if not relevant:
            skipped.append(cid)
            continue
        chunks, question = c["chunks"], c["question"]
        store = rag.VectorStore(chunks, model=cfg.embed_model, query_prefix=cfg.query_prefix)
        dense = [ch["id"] for ch, _ in store.search(question, len(chunks))]
        by_id = {ch["id"]: ch for ch in chunks}
        cand = [by_id[i] for i in dense[:min(pool, len(chunks))]]
        row = {"case": cid, "n_relevant": len(relevant), "at": {}}
        for k in top_ks:
            plain = [ch["id"] for ch, _ in rag.rerank(question, cand, k,
                                                      model=cfg.rerank_model, span_bonus=0.0)]
            spanned = [ch["id"] for ch, _ in rag.rerank(question, cand, k,
                                                        model=cfg.rerank_model,
                                                        span_bonus=rag.SPAN_BONUS)]
            row["at"][str(k)] = {
                "unreranked": round(_recall(dense, relevant, k), 4),
                "reranked": round(_recall(plain, relevant, k), 4),
                "reranked_span_bonus": round(_recall(spanned, relevant, k), 4),
                "ceiling": round(min(1.0, k / len(relevant)), 4),
            }
        rows.append(row)

    def mean(k, field):
        return round(sum(r["at"][str(k)][field] for r in rows) / len(rows), 4) if rows else None

    return {"pool": pool, "top_ks": list(top_ks), "cases": rows, "skipped": skipped,
            "embed_model": cfg.embed_model, "rerank_model": cfg.rerank_model,
            "span_bonus": rag.SPAN_BONUS,
            "mean": {str(k): {f: mean(k, f) for f in
                              ("unreranked", "reranked", "reranked_span_bonus", "ceiling")}
                     for k in top_ks}}


def render_sweep(d: dict) -> str:
    L = ["# Recall against the top-k cut, candidate pool held at "
         f"top-{d['pool']}", "",
         "Generated by `python scripts/measure_retrieval_depth.py --sweep`. Offline: no PubMed "
         f"call and no LLM. Embeddings `{d['embed_model']}`, reranker `{d['rerank_model']}`.",
         "",
         "`top_k` is how many passages the generator is given to read. It is not a scoring "
         "threshold and nothing in `agent/scoring.py` is touched by it. The pool is fixed at "
         f"top-{d['pool']}, which already holds 0.917 of the relevant passages, so what moves "
         "below is the cut and not the search.", "",
         f"| top_k | not reranked | reranked | reranked + span bonus "
         f"({d.get('span_bonus')}) | ceiling at this k |",
         "|---|---|---|---|---|"]
    for k in d["top_ks"]:
        m = d["mean"][str(k)]
        L.append(f"| {k} | {m['unreranked']:.3f} | {m['reranked']:.3f} | "
                 f"**{m['reranked_span_bonus']:.3f}** | {m['ceiling']:.3f} |")
    L += ["", "Per case, not reranked:", "",
          "| case | relevant | " + " | ".join(f"k={k}" for k in d["top_ks"]) + " |",
          "|---|---|" + "---|" * len(d["top_ks"])]
    for r in d["cases"]:
        L.append(f"| `{r['case']}` | {r['n_relevant']} | "
                 + " | ".join(f"{r['at'][str(k)]['unreranked']:.3f}" for k in d["top_ks"]) + " |")
    if d["skipped"]:
        L += ["", "Excluded, no relevant passage in the corpus: "
              + ", ".join(f"`{c}`" for c in d["skipped"]) + "."]
    L += ["", "Reproduce: `python scripts/measure_retrieval_depth.py --sweep`"]
    return "\n".join(L)


def render(d: dict) -> str:
    k, pools = d["top_k"], sorted(d["reranked_mean"], key=int)
    L = [f"# Dense recall by depth, and what the reranker does with each pool size", "",
         f"Generated by `python scripts/measure_retrieval_depth.py`. Offline: no PubMed call "
         f"and no LLM. Embeddings `{d['embed_model']}`, reranker `{d['rerank_model']}`, "
         f"corpus cache built {d['corpus_cache_built_at']}. "
         f"{d['n_cases_scored']} of {d['n_cases_total']} cases scored.", ""]
    if d["skipped"]:
        L += ["Excluded, recall undefined:", ""]
        for s in d["skipped"]:
            L.append(f"- `{s['case']}` — {s['n_chunks']} chunks, {s['why']}.")
        L.append("")
    L += ["## How deep the relevant passages sit in the dense ranking", "",
          "| case | chunks | relevant | ranks of the relevant passages | "
          + " | ".join(f"r@{x}" for x in (5, 10, 20, 50, 100)) + " |",
          "|---|---|---|---|" + "---|" * 5]
    for r in d["cases"]:
        L.append(f"| `{r['case']}` | {r['n_chunks']} | {r['n_relevant']} | "
                 + ", ".join(str(x) for x in r["ranks_of_relevant"]) + " | "
                 + " | ".join(f"{r['dense'][f'r@{x}']:.3f}" for x in (5, 10, 20, 50, 100)) + " |")
    L.append("| **mean** | | | | "
             + " | ".join(f"**{d['dense_mean'][f'r@{x}']:.3f}**" for x in (5, 10, 20, 50, 100))
             + " |")
    L += ["", f"## The three settings, at k={k}", "",
          "`pool, no rerank` is the control: enlarging the pool cannot by itself change the "
          f"top-{k}, because the top-{k} of a ranking does not depend on how much of that "
          "ranking was carried along. Any difference must come from the reranker.", "",
          f"| candidate pool | relevant passages inside the pool | recall@{k}, pool not "
          f"reranked | recall@{k} after rerank | top-{k} changed |",
          "|---|---|---|---|---|"]
    for p in pools:
        m = d["reranked_mean"][p]
        L.append(f"| top-{p} | {m['recall_in_pool']:.3f} | {m['pool_unreranked']:.3f} | "
                 f"**{m['after_rerank']:.3f}** | {m['changed_top_k']}/{d['n_cases_scored']} |")
    L += ["", f"Ceiling for mean recall@{k} on this set: **{d['ceiling_recall_at_k']:.3f}** — "
          f"two cases have more relevant passages than a top-{k} has slots, so 1.000 is not "
          "reachable however good the ranking is.", "",
          "Reproduce: `python scripts/measure_retrieval_depth.py`"]
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", default="results/corpus_cache.json")
    ap.add_argument("--pools", type=int, nargs="+", default=list(POOLS))
    ap.add_argument("--out", default="results")
    ap.add_argument("--sweep", action="store_true",
                    help="sweep the top-k cut with the pool fixed, instead of sweeping the pool")
    ap.add_argument("--top-ks", type=int, nargs="+", default=list(TOP_KS))
    ap.add_argument("--sweep-pool", type=int, default=SWEEP_POOL)
    args = ap.parse_args(argv)
    cache = json.loads((ROOT / args.cache).read_text(encoding="utf-8"))
    if args.sweep:
        d = sweep_top_k(cache, pool=args.sweep_pool, top_ks=tuple(args.top_ks))
        out = ROOT / args.out
        (out / "topk_sweep.json").write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
        (out / "topk_sweep.md").write_text(render_sweep(d) + "\n", encoding="utf-8")
        print(render_sweep(d))
        return 0
    d = measure(cache, pools=tuple(args.pools))
    out = ROOT / args.out
    (out / "retrieval_depth.json").write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
    (out / "retrieval_depth.md").write_text(render(d) + "\n", encoding="utf-8")
    print(render(d))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
