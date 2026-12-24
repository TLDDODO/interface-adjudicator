"""One embedding model at a time, on the same corpus and the same labels.

    python scripts/compare_embedders.py --model BAAI/bge-small-en-v1.5
    python scripts/compare_embedders.py --model ncbi/MedCPT-Query-Encoder
    python scripts/compare_embedders.py --render        # rebuild the table only

Each run measures ONE model and appends its row to results/embedder_comparison.json, so an
interrupted session never loses the models already measured and never has to re-measure one.
The corpus is cached in results/corpus_cache.json: embedding is the slow part, and every
model must see exactly the same passages for the comparison to mean anything.

Labels, corpus and recall come from scripts/diagnose_retrieval.py - the same definitions the
diagnosis uses, not a second copy.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from agent import cases, rag  # noqa: E402
import diagnose_retrieval as diag  # noqa: E402

OUT = ROOT / "results" / "embedder_comparison.json"
CORPUS_CACHE = ROOT / "results" / "corpus_cache.json"


def corpus(refresh: bool = False) -> dict:
    """Every model sees the same passages. Cached, because refetching PubMed per model would
    let the corpus drift between models and make the comparison meaningless."""
    if CORPUS_CACHE.exists() and not refresh:
        return json.loads(CORPUS_CACHE.read_text(encoding="utf-8"))
    data = {"built_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "retmax": diag.RETMAX, "sort": "relevance", "cases": {}}
    for case in [cases.default_case()] + cases.load_benchmark():
        _records, chunks, pmids = diag.corpus_for(case)
        spans = diag.reference(case)
        data["cases"][case.id] = {
            "question": diag.question_for(case), "pmids": pmids, "chunks": chunks,
            "reference_spans": [list(s) for s in spans],
            "relevant_ids": diag.label(chunks, spans, require_context=True, width_cap=2.0)}
    CORPUS_CACHE.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")
    return data


def measure(model: str, data: dict, k: int) -> dict:
    rows, per_case = [], {}
    started = time.perf_counter()
    dim = None
    for case_id, c in data["cases"].items():
        if not c["relevant_ids"]:
            continue                               # nothing to score this case against
        cfg = rag.RagConfig(embed_model=model)
        r = diag.recall_rows(c["chunks"], c["question"], c["relevant_ids"], cfg, k)
        per_case[case_id] = r
        rows.append(r)
        if dim is None:
            dim = int(rag.embed([c["question"]], model=model, query=True).shape[1])

    def mean(key):
        vals = [r[key] for r in rows if r.get(key) is not None]
        return round(sum(vals) / len(vals), 4) if vals else None

    return {"model": model, "dim": dim, "scorable_cases": len(rows),
            "vector": mean("vector"), "keyword": mean("keyword"),
            "fused_before_rerank": mean("fused_before_rerank"),
            "final": mean("final_after_rerank"),
            "seconds": round(time.perf_counter() - started, 1),
            "backend": "transformers" if model in rag.TRANSFORMERS_MODELS else "fastembed",
            "measured_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "per_case": per_case}


def load() -> dict:
    if OUT.exists():
        return json.loads(OUT.read_text(encoding="utf-8"))
    return {"k": rag.RagConfig().top_k, "models": {}}


def render(store: dict) -> str:
    models = store["models"]
    k = store["k"]
    L = ["<!-- GENERATED:EMBEDDERS:START -->",
         f"| embedding model | backend | dim | cases | vector | keyword | fused | final |",
         "|---|---|---|---|---|---|---|---|"]
    best = max((m for m in models.values() if m.get("vector") is not None),
               key=lambda m: m["vector"], default=None)
    for name, m in sorted(models.items(), key=lambda kv: -(kv[1].get("vector") or -1)):
        mark = " **(best dense)**" if best and name == best["model"] else ""
        f = lambda x: "n/a" if x is None else f"{x:.4f}"      # noqa: E731
        L.append(f"| `{name}`{mark} | {m['backend']} | {m['dim']} | {m['scorable_cases']} | "
                 f"{f(m['vector'])} | {f(m['keyword'])} | {f(m['fused_before_rerank'])} | "
                 f"{f(m['final'])} |")
    L += ["", f"recall@{k}, same corpus and same labels for every row "
          f"(`results/corpus_cache.json`, built {store.get('corpus_built_at', 'n/a')}). "
          "The keyword column does not depend on the embedding model and is shown only to "
          "confirm the corpus really is identical across rows.",
          "<!-- GENERATED:EMBEDDERS:END -->"]
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", help="one model to measure and append")
    ap.add_argument("--refresh-corpus", action="store_true")
    ap.add_argument("--render", action="store_true", help="rebuild the table and exit")
    args = ap.parse_args(argv)
    store = load()
    if args.model:
        data = corpus(refresh=args.refresh_corpus)
        store["corpus_built_at"] = data["built_at"]
        row = measure(args.model, data, store["k"])
        store["models"][args.model] = row
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(store, indent=2, ensure_ascii=False) + "\n",
                       encoding="utf-8")
        print(f"{args.model}: vector {row['vector']} keyword {row['keyword']} "
              f"final {row['final']} ({row['seconds']}s, dim {row['dim']}, "
              f"{row['scorable_cases']} scorable cases)")
    if args.model or args.render:
        print(render(store))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
