"""Stage 1 — retrieve the FAT10-MAD2 binding-region claim FROM the literature
(PubMed), instead of hard-coding it. An LLM reads the real abstracts and extracts
which FAT10 region binds MAD2.

Honest: if the live PubMed query is unavailable (network policy), it falls back to
the cited known result and SAYS SO (retrieved_live=False), so the pipeline still
runs but never pretends a hand-fed fact was searched.

    python -m agent.literature
"""
from __future__ import annotations
import json
import os
import re
import urllib.parse
import urllib.request

from . import metrics, net

from .llm_client import make_client, MODEL

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


def _get(url: str) -> str:
    """Retrying, cached GET. Raises net.UpstreamUnavailable once the attempts are spent."""
    return net.fetch(url, source="PubMed").decode()


def _parse_json(raw: str, url: str) -> dict:
    """A truncated or malformed body is an upstream failure, not a crash site."""
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError) as exc:
        raise net.UpstreamUnavailable("PubMed", url, 1,
                                      f"malformed response body: {type(exc).__name__}") from exc


def _extract_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return {"raw": (text or "")[:300]}
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return {"raw": (text or "")[:300]}


def search_pubmed(query: str, retmax: int = 5, exclude_pmids=(), sort: str = "relevance"):
    """`exclude_pmids` (benchmark leak filter): fetch extra hits, drop those PMIDs, keep retmax.

    `sort` defaults to relevance. PubMed's own default orders by date, which for these
    queries returned the newest papers mentioning the two names - 2026 cell-biology work
    that states no interface residues - and crowded out the structural papers that do.
    Measured in `results/retrieval_diagnosis.md`.
    """
    q = urllib.parse.quote(query)
    fetch_n = retmax + len(exclude_pmids)
    try:
        sort_arg = f"&sort={urllib.parse.quote(sort)}" if sort else ""
        es = _get(f"{EUTILS}/esearch.fcgi?db=pubmed&retmode=json&retmax={fetch_n}&term={q}{sort_arg}")
    except Exception:
        metrics.call("PubMed", 0, ok=False)
        raise
    try:
        found = _parse_json(es, EUTILS)["esearchresult"]["idlist"]
    except (KeyError, TypeError) as exc:
        metrics.call("PubMed", 0, ok=False)
        raise net.UpstreamUnavailable("PubMed", EUTILS, 1,
                                      f"unexpected response shape: {type(exc).__name__}") from exc
    metrics.call("PubMed", len(found))
    ids = [i for i in found if i not in exclude_pmids][:retmax]
    if not ids:
        return [], ""
    try:
        abstracts = _get(f"{EUTILS}/efetch.fcgi?db=pubmed&rettype=abstract&retmode=text&id={','.join(ids)}")
    except Exception:
        metrics.call("PubMed", 0, ok=False)
        raise
    metrics.call("PubMed", len(ids))
    return ids, abstracts


EUROPEPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest"


def _strip_xml(xml: str) -> str:
    """JATS full text to plain text, keeping the sections that carry residue numbers.

    Interface residues are stated in Results and Methods, almost never in the abstract, which
    is why this source exists at all. Tables and figure captions are kept for the same reason;
    references are dropped, because a reference list is a dense block of page ranges that look
    exactly like residue ranges to the retriever.
    """
    body = re.sub(r"<ref-list\b.*?</ref-list>", " ", xml, flags=re.S)
    body = re.sub(r"<(front|back|journal-meta|article-meta)\b.*?</\1>", " ", body, flags=re.S)
    body = re.sub(r"<[^>]+>", " ", body)
    body = (body.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
            .replace("&#x02013;", "-").replace("&#8211;", "-").replace("&#x2013;", "-"))
    return re.sub(r"\s+", " ", body).strip()


def fetch_full_text(pmcid: str) -> str | None:
    """Open-access full text for one PMC id, or None when Europe PMC has none.

    No API key and no registration; `www.ebi.ac.uk` is the same host PDBe is already on.
    """
    try:
        raw = _get(f"{EUROPEPMC}/{pmcid}/fullTextXML")
    except Exception:
        metrics.call("EuropePMC", 0, ok=False)
        return None
    if not raw.lstrip().startswith("<"):            # the 404 body is JSON, not XML
        metrics.call("EuropePMC", 0, ok=False)
        return None
    metrics.call("EuropePMC", 1)
    text = _strip_xml(raw)
    return text or None


def search_europepmc(query: str, retmax: int = 5, exclude_pmids=(), *, want_full_text=True):
    """Europe PMC search, returning full text where the paper is open access.

    Returns `(ids, records)` where each record carries `source_kind`: "full_text" when the
    body was retrieved, "abstract" when it fell back. The agent and the report label evidence
    with that field, so a reader can tell which half of the corpus a claim came from.

    `exclude_pmids` is the same benchmark leak filter `search_pubmed` applies, and it is
    applied here before anything is fetched: a held-out paper's full text must never be
    downloaded, let alone indexed. Extra hits are requested to make up the count after
    filtering, and the extras go through the same filter.
    """
    q = urllib.parse.quote(query)
    fetch_n = retmax + len(exclude_pmids)
    url = (f"{EUROPEPMC}/search?query={q}&format=json&pageSize={fetch_n}"
           f"&resultType=core")
    try:
        raw = _get(url)
    except Exception:
        metrics.call("EuropePMC", 0, ok=False)
        raise
    try:
        hits = _parse_json(raw, EUROPEPMC)["resultList"]["result"]
    except (KeyError, TypeError) as exc:
        metrics.call("EuropePMC", 0, ok=False)
        raise net.UpstreamUnavailable("EuropePMC", EUROPEPMC, 1,
                                      f"unexpected response shape: {type(exc).__name__}") from exc
    metrics.call("EuropePMC", len(hits))
    excluded = {str(p) for p in exclude_pmids}
    records, ids = [], []
    for hit in hits:
        pmid = str(hit.get("pmid") or "")
        pmcid = hit.get("pmcid")
        if not pmid or pmid in excluded:
            continue                                 # leak filter, before any fetch
        text, kind = (hit.get("abstractText") or ""), "abstract"
        if want_full_text and pmcid and hit.get("isOpenAccess") == "Y":
            full = fetch_full_text(pmcid)
            if full:
                text, kind = full, "full_text"
        if not text:
            continue
        records.append({"pmid": pmid, "pmcid": pmcid, "source_kind": kind,
                        "title": hit.get("title") or "", "text": text})
        ids.append(pmid)
        if len(ids) >= retmax:
            break
    return ids, records


def _flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    return default if raw is None else raw.strip().lower() not in ("0", "off", "false", "no", "")


FALLBACK = {
    "retrieved_live": False,
    "claim": "MAD2 binds the N-terminal (first) ubiquitin-like domain of FAT10",
    "evidence_quote": "(fallback: live PubMed unavailable from this network)",
    "source": "Theng et al. 2014 PNAS (FAT10-MAD2 interaction); UniProt O15205",
    "pmids": [],
}


def retrieve_binding_region_rag(query: str, pmids, exclude_pmids=()) -> dict | None:
    """The T7 pipeline: parse -> chunk -> embed -> hybrid retrieve -> rerank -> generate with
    verified citations. Returns None when it cannot run, so the caller keeps the older path.

    What this adds over handing the model a block of abstract text: the answer can only cite
    passages it was actually given, and every citation is checked afterwards. See
    docs/rag_pipeline.md and results/rag_metrics.md.
    """
    from . import rag
    if not any(rag.available().values()) and not rag.RagConfig().use_keyword:
        return None
    held_out = {str(x) for x in exclude_pmids}
    pmids = [p for p in pmids if str(p) not in held_out]
    if not pmids:
        return None
    try:
        _records, chunks = rag.build_corpus(pmids, rag.RagConfig())
    except Exception:
        return None
    if not chunks:
        return None
    out = rag.answer_question(
        f"{query}. Which residues or domain form the interface?", chunks, rag.RagConfig())
    if out.get("status") != "ok":
        return None
    answer, grounding = out.get("answer") or {}, out.get("grounding") or {}
    citations = grounding.get("citations") or {}
    cited = citations.get("cited") or []
    verified = citations.get("all_citations_verified")
    # The provenance string is read verbatim by analysis/build_report.py and printed under a
    # "live PubMed" label, so it must state what actually happened. Saying "citations
    # verified" when verification was switched off, or when it failed, would be the exact
    # false label this step exists to prevent.
    if verified is True:
        note = "retrieved passages, every citation verified against them"
    elif verified is False:
        note = "retrieved passages, CITATIONS NOT VERIFIED"
    else:
        note = "retrieved passages, citation verification was switched off"
    # No citation means no paper was shown to support the claim. Listing the whole corpus
    # here would attribute it to papers that were merely in the index.
    source = (f"PubMed PMIDs {', '.join(cited)} ({note})" if cited
              else f"PubMed, {len(pmids)} abstract(s) indexed; the answer cited none ({note})")
    return {
        "retrieved_live": True,
        "claim": answer.get("claim") or "",
        "evidence_quote": (out.get("passages") or [{}])[0].get("id", ""),
        "region": answer.get("region") or "",
        "domain": answer.get("domain") or "",
        "source": source,
        "pmids": cited,
        "pipeline": "rag",
        "grounding": {k: grounding.get(k) for k in
                      ("intrinsic_hallucination", "extrinsic_hallucination")},
        "citations_verified": verified,
        "retrieval": out.get("retrieval"),
        "flags": out.get("flags", []),
    }


def retrieve_binding_region(query: str = "FAT10 MAD2 interaction ubiquitin-like domain") -> dict:
    try:
        ids, abstracts = search_pubmed(query)
    except Exception as exc:  # network blocked / timeout
        out = dict(FALLBACK)
        out["error"] = f"{type(exc).__name__}"
        return out
    if not abstracts.strip():
        return dict(FALLBACK)

    if _flag("LITERATURE_RAG", True):
        rag_out = retrieve_binding_region_rag(query, ids)
        if rag_out is not None:
            return rag_out

    client = make_client()
    prompt = (
        "From these PubMed abstracts about FAT10 and MAD2, extract which REGION or "
        "DOMAIN of FAT10 binds MAD2 (e.g. the N-terminal / first ubiquitin-like domain). "
        "Use ONLY what the abstracts state. Answer ONLY as JSON with keys "
        '"claim", "evidence_quote", "pmid_hint".\n\nAbstracts:\n' + abstracts[:6000])
    msg = client.chat.completions.create(
        model=MODEL, temperature=0,
        messages=[{"role": "user", "content": prompt}])
    out = _extract_json(msg.choices[0].message.content)
    out["retrieved_live"] = True
    out["pmids"] = ids
    out.setdefault("source", f"PubMed PMIDs {', '.join(ids)}")
    return out


if __name__ == "__main__":
    r = retrieve_binding_region()
    print(json.dumps(r, indent=2, ensure_ascii=False))
