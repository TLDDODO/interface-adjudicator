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
# Embedding a full-text corpus is tens of minutes of CPU and every model re-embeds the same
# passages, so this script caches vectors on disk. Keyed on model and exact texts, so a
# changed corpus misses. Set before agent.rag is imported, since it reads the variable once.
os.environ.setdefault("RAG_EMBED_CACHE", str(ROOT / "results" / "embed_cache"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from agent import cases, literature, rag  # noqa: E402
import diagnose_retrieval as diag  # noqa: E402

OUT = ROOT / "results" / "embedder_comparison.json"
CACHES = {"abstract": ROOT / "results" / "corpus_cache.json",
          "fulltext": ROOT / "results" / "corpus_cache_fulltext.json"}
# Full text is ~100x an abstract, so it needs bigger passages: a 700-character window over a
# whole paper produces hundreds of chunks and splits a Results paragraph across several.
FULLTEXT_CHUNK = {"chunk_size": 1600, "chunk_overlap": 320}


def chunk_stats(chunks: list[dict]) -> dict:
    """Printed for every corpus, because the chunking is the step most likely to destroy the
    thing being retrieved. `residue_spans_*` is the check that matters: if chunking cut a
    residue range in half, the count inside the chunks would fall below the count in the
    source text."""
    import statistics
    lengths = sorted(len(c["text"]) for c in chunks) or [0]
    joined = " ".join(c["text"] for c in chunks)
    from collections import Counter
    by_section = Counter(c.get("section", "abstract") for c in chunks)
    spans_by_section = {name: len(rag.RESIDUE_SPAN.findall(
        " ".join(c["text"] for c in chunks if c.get("section", "abstract") == name)))
        for name in by_section}
    return {"chunks": len(chunks),
            "chars_min": lengths[0], "chars_median": int(statistics.median(lengths)),
            "chars_max": lengths[-1],
            "residue_spans_in_chunks": len(rag.RESIDUE_SPAN.findall(joined)),
            "chunks_by_section": dict(by_section),
            "residue_spans_by_section": spans_by_section}


def corpus(kind: str = "abstract", refresh: bool = False) -> dict:
    """Every model sees the same passages. Cached, because refetching per model would let the
    corpus drift between models and make the comparison meaningless."""
    cache = CACHES[kind]
    if cache.exists() and not refresh:
        return json.loads(cache.read_text(encoding="utf-8"))
    data = {"built_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "kind": kind, "retmax": diag.RETMAX, "sort": "relevance", "cases": {}}
    if kind == "fulltext":
        data["chunking"] = FULLTEXT_CHUNK
    for case in [cases.default_case()] + cases.load_benchmark():
        question = diag.question_for(case)
        spans = diag.reference(case)
        if kind == "abstract":
            _records, chunks, pmids = diag.corpus_for(case)
            source_text = ""
        else:
            pmids, records, source_text = _fulltext_records(case, question)
            chunks = rag.chunk_records(records, size=FULLTEXT_CHUNK["chunk_size"],
                                       overlap=FULLTEXT_CHUNK["chunk_overlap"])
        stats = chunk_stats(chunks)
        if source_text:
            # The same count taken before chunking. Equal or higher inside the chunks is fine
            # (the overlap can repeat one); lower means a range was cut.
            stats["residue_spans_in_source"] = len(rag.RESIDUE_SPAN.findall(source_text))
            stats["none_cut_by_chunking"] = (
                stats["residue_spans_in_chunks"] >= stats["residue_spans_in_source"])
            stats["full_text_papers"] = sum(
                1 for c in chunks if c.get("source_kind") == "full_text")
        data["cases"][case.id] = {
            "question": question, "pmids": pmids, "chunks": chunks, "chunk_stats": stats,
            "reference_spans": [list(s) for s in spans],
            "relevant_ids": diag.label(chunks, spans, require_context=True, width_cap=2.0)}
        print(f"  {case.id:14s} {stats['chunks']:4d} chunks, median {stats['chars_median']:5d} "
              f"chars, {stats['residue_spans_in_chunks']:3d} residue spans"
              + (f", source had {stats['residue_spans_in_source']}, none cut: "
                 f"{stats['none_cut_by_chunking']}" if source_text else "")
              + f", {len(data['cases'][case.id]['relevant_ids'])} relevant")
    cache.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")
    return data


def _fulltext_records(case, question):
    """Europe PMC records for one case, through the same leak filter as every other source."""
    banned = diag.leakage.co_complex_pmids(case)
    pmids, records = literature.search_europepmc(question, retmax=diag.RETMAX,
                                                 exclude_pmids=banned)
    assert not (set(pmids) & set(banned)), "leak filter let a co-complex paper through"
    source_text = " ".join(r["text"] for r in records)
    return pmids, records, source_text


def ceiling(data: dict, k: int) -> float | None:
    """The highest recall@k these cases allow. A case with more relevant passages than k
    cannot be fully recalled in k slots, so a deeper corpus is scored against a lower
    maximum - without this the full-text numbers read as a collapse when they are partly a
    larger denominator."""
    per_case = [len(c["relevant_ids"]) for c in data["cases"].values() if c["relevant_ids"]]
    if not per_case:
        return None
    return round(sum(min(k, n) / n for n in per_case) / len(per_case), 4)


# A4: the three section configurations to compare, on the same corpus and the same labels.
# "results_methods" is where interface residues are stated; "weighted" keeps every passage
# reachable but prefers those two.
SECTION_CONFIGS = {
    "none": {},
    "results_methods": {"sections": ("results", "methods", "abstract")},
    "weighted": {"section_weights": {"results": 1.5, "methods": 1.3, "abstract": 1.2,
                                     "discussion": 1.0, "introduction": 0.8}},
}


def measure(model: str, data: dict, k: int, section_config: str = "none") -> dict:
    rows, per_case = [], {}
    started = time.perf_counter()
    dim = None
    extra = SECTION_CONFIGS[section_config]
    for case_id, c in data["cases"].items():
        if not c["relevant_ids"]:
            continue                               # nothing to score this case against
        cfg = rag.RagConfig(embed_model=model, **extra)
        r = diag.recall_rows(c["chunks"], c["question"], c["relevant_ids"], cfg, k)
        per_case[case_id] = r
        rows.append(r)
        if dim is None:
            dim = int(rag.embed([c["question"]], model=model, query=True).shape[1])

    def mean(key):
        vals = [r[key] for r in rows if r.get(key) is not None]
        return round(sum(vals) / len(vals), 4) if vals else None

    cap = ceiling(data, k)
    vec = mean("vector")
    return {"model": model, "dim": dim, "scorable_cases": len(rows),
            "section_config": section_config,
            "recall_ceiling": cap,
            "relevant_labels": sum(len(c["relevant_ids"]) for c in data["cases"].values()),
            # recall@k as a share of what k slots can hold, so two corpora of different depth
            # can be compared at all. Reported beside recall@k, never instead of it.
            "vector_share_of_ceiling": (None if (vec is None or not cap)
                                        else round(vec / cap, 4)),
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
         "| embedding model | corpus | sections | dim | cases | labels | ceiling | vector | "
         "vector / ceiling | keyword | fused | final |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    # "Best" is only meaningful within one corpus: two corpora have different ceilings.
    best = {}
    for name, m in models.items():
        c = (m.get("corpus", "abstract"), m.get("section_config", "none"))
        if m.get("vector") is not None and m["vector"] > (best.get(c, {}).get("vector", -1)):
            best[c] = {"key": name, "vector": m["vector"]}
    for name, m in sorted(models.items(),
                          key=lambda kv: (kv[1].get("corpus", "abstract"),
                                          kv[1].get("section_config", "none"),
                                          -(kv[1].get("vector") or -1))):
        c = (m.get("corpus", "abstract"), m.get("section_config", "none"))
        mark = " **(best on this corpus)**" if best.get(c, {}).get("key") == name else ""
        f = lambda x: "n/a" if x is None else f"{x:.4f}"      # noqa: E731
        L.append(f"| `{m['model']}`{mark} | {m.get('corpus', 'abstract')} | "
                 f"{m.get('section_config', 'none')} | {m['dim']} | "
                 f"{m['scorable_cases']} | {m.get('relevant_labels', '?')} | "
                 f"{f(m.get('recall_ceiling'))} | {f(m['vector'])} | "
                 f"{f(m.get('vector_share_of_ceiling'))} | {f(m['keyword'])} | "
                 f"{f(m['fused_before_rerank'])} | {f(m['final'])} |")
    L += ["", f"recall@{k}. Within one corpus every row sees identical passages and identical "
          "labels; the keyword column does not depend on the embedding model and is shown to "
          "confirm that. **Rows from different corpora are not comparable as raw recall**: "
          f"`ceiling` is the highest recall@{k} that corpus's label counts allow, and "
          "`vector / ceiling` is the share of it the dense arm reached, which is the column "
          "to compare across corpora.",
          "<!-- GENERATED:EMBEDDERS:END -->"]
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", help="one model to measure and append")
    ap.add_argument("--corpus", choices=sorted(CACHES), default="abstract")
    ap.add_argument("--build-corpus", action="store_true",
                    help="build and cache the corpus, print its chunk statistics, and stop")
    ap.add_argument("--refresh-corpus", action="store_true")
    ap.add_argument("--refresh-meta", action="store_true",
                    help="recompute ceiling and label counts from the cached corpora")
    ap.add_argument("--render", action="store_true", help="rebuild the table and exit")
    ap.add_argument("--sections", choices=sorted(SECTION_CONFIGS), default="none",
                    help="A4: which section configuration to measure")
    args = ap.parse_args(argv)
    store = load()
    if args.refresh_meta:
        # Ceiling and label count depend only on the corpus, not on the model, so they can be
        # filled in for rows measured before those fields existed - without re-measuring.
        for key, row in store["models"].items():
            data = corpus(row.get("corpus", "abstract"))
            row["recall_ceiling"] = ceiling(data, store["k"])
            row["relevant_labels"] = sum(len(c["relevant_ids"])
                                         for c in data["cases"].values())
            vec, cap = row.get("vector"), row["recall_ceiling"]
            row["vector_share_of_ceiling"] = (None if (vec is None or not cap)
                                              else round(vec / cap, 4))
        OUT.write_text(json.dumps(store, indent=2, ensure_ascii=False) + "\n",
                       encoding="utf-8")
        print(render(store))
        return 0
    if args.build_corpus:
        print(f"building the {args.corpus} corpus:")
        data = corpus(args.corpus, refresh=args.refresh_corpus)
        print(f"cached in {CACHES[args.corpus].relative_to(ROOT)}, built {data['built_at']}")
        return 0
    if args.model:
        data = corpus(args.corpus, refresh=args.refresh_corpus)
        store.setdefault("corpora", {})[args.corpus] = data["built_at"]
        store["corpus_built_at"] = data["built_at"]
        key = args.model if args.corpus == "abstract" else f"{args.model} [{args.corpus}]"
        if args.sections != "none":
            key = f"{key} [sections: {args.sections}]"
        row = measure(args.model, data, store["k"], args.sections)
        row["corpus"] = args.corpus
        store["models"][key] = row
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(store, indent=2, ensure_ascii=False) + "\n",
                       encoding="utf-8")
        print(f"{key}: vector {row['vector']} keyword {row['keyword']} "
              f"final {row['final']} ({row['seconds']}s, dim {row['dim']}, "
              f"{row['scorable_cases']} scorable cases)")
    if args.model or args.render:
        print(render(store))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
