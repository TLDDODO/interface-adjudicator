"""A1 health check: is each embedding model wired the way its authors specify?

    python scripts/health_check_retrieval.py
    python scripts/health_check_retrieval.py --model ncbi/MedCPT-Query-Encoder

The test is self-retrieval: take a passage out of the corpus, use it verbatim as the query,
and ask the index for the top hit. A correctly wired retrieval model must return that same
passage at rank 1. If it does not, the wiring is wrong - wrong pooling, wrong prefix, wrong
tower, wrong normalisation - and **every recall number measured with it is void**.

Prints each model's configuration beside its result, so the wiring is visible rather than
assumed. Writes results/retrieval_health.json.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
os.environ.setdefault("RAG_EMBED_CACHE", str(ROOT / "results" / "embed_cache"))
from agent import rag  # noqa: E402

OUT = ROOT / "results" / "retrieval_health.json"
CANDIDATES = [
    "sentence-transformers/all-MiniLM-L6-v2",
    "BAAI/bge-small-en-v1.5",
    "ncbi/MedCPT-Query-Encoder",
    "NeuML/pubmedbert-base-embeddings",
    "allenai/specter2_base",
]
# How many passages to probe per model. Each probe is one query against the whole index.
PROBES = 8


def describe(model: str) -> dict:
    """What this model is actually configured to do, field by field."""
    spec = rag.TRANSFORMERS_MODELS.get(model, {})
    prefix = rag.QUERY_PREFIX if model.startswith("BAAI/bge") else None
    return {
        "model": model,
        "backend": "transformers" if spec else "fastembed",
        "query_side": model,
        "document_side": spec.get("passage_model", model),
        "two_tower": bool(spec.get("passage_model")),
        "query_prefix": prefix,
        "pooling": spec.get("pooling", "fastembed default (model card)"),
        "adapter": spec.get("adapter"),
        "max_len": spec.get("max_len"),
    }


def self_retrieval(model: str, chunks: list[dict], probes: int) -> dict:
    """Each probe: a passage used verbatim as its own query. Rank 1 expected."""
    import numpy as np
    store = rag.VectorStore(chunks, model=model)
    info = describe(model)
    info["dim"] = int(store.index.d)
    vecs = rag.embed([c["text"] for c in chunks[:1]], model=model)
    info["normalised"] = bool(abs(float(np.linalg.norm(vecs[0])) - 1.0) < 1e-3)
    step = max(1, len(chunks) // probes)
    picked = [chunks[i] for i in range(0, len(chunks), step)][:probes]
    ranks, details = [], []
    for chunk in picked:
        hits = store.search(chunk["text"], k=min(10, len(chunks)))
        ids = [h[0]["id"] if isinstance(h, tuple) else h["id"] for h in hits]
        rank = ids.index(chunk["id"]) + 1 if chunk["id"] in ids else None
        ranks.append(rank)
        details.append({"probe": chunk["id"], "rank": rank, "top_hit": ids[0] if ids else None})
    at_1 = sum(1 for r in ranks if r == 1)
    info.update(probes=len(picked), rank_1=at_1,
                passed=at_1 == len(picked), ranks=ranks, details=details)
    return info


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", action="append", dest="models")
    ap.add_argument("--probes", type=int, default=PROBES)
    ap.add_argument("--case", default="mdm2_p53")
    args = ap.parse_args(argv)

    cache = json.loads((ROOT / "results" / "corpus_cache.json").read_text(encoding="utf-8"))
    chunks = cache["cases"][args.case]["chunks"]
    print(f"corpus: {args.case}, {len(chunks)} passages, {args.probes} probes each\n")

    rows = []
    for model in (args.models or CANDIDATES):
        try:
            row = self_retrieval(model, chunks, args.probes)
        except Exception as exc:                 # a model that will not load is not a result
            row = {**describe(model), "error": f"{type(exc).__name__}: {exc}"[:300],
                   "passed": False}
            print(f"{model:45s} ERROR {row['error'][:80]}")
            rows.append(row)
            continue
        verdict = "PASS" if row["passed"] else "FAIL"
        print(f"{model:45s} {verdict}  rank-1 {row['rank_1']}/{row['probes']}  "
              f"dim {row['dim']}  normalised {row['normalised']}")
        print(f"{'':45s}   query side : {row['query_side']}")
        print(f"{'':45s}   doc side   : {row['document_side']}"
              f"{'  (two-tower)' if row['two_tower'] else ''}")
        print(f"{'':45s}   prefix     : {row['query_prefix'] or 'none'}")
        print(f"{'':45s}   pooling    : {row['pooling']}")
        if row.get("adapter"):
            print(f"{'':45s}   adapter    : {row['adapter']} (active in the forward pass)")
        if not row["passed"]:
            print(f"{'':45s}   ranks      : {row['ranks']}")
        rows.append(row)

    OUT.write_text(json.dumps(
        {"generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
         "case": args.case, "passages": len(chunks), "probes": args.probes,
         "models": rows}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    failed = [r["model"] for r in rows if not r["passed"]]
    print(f"\nwrote {OUT.relative_to(ROOT)}")
    if failed:
        print("WIRED WRONG (their recall numbers are void): " + ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
