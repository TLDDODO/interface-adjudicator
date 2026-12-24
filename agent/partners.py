"""Which face does this protein use when it binds *other* partners?

Proteins reuse binding surfaces: a residue that forms the interface in several different
complexes is interface-prone, and that is evidence about a pair for which no complex has
ever been solved. This module reads PDBe's graph API
(`/pdbe/graph-api/uniprot/interface_residues/<accession>`), which reports, per partner, the
UniProt-numbered residues that sit in the interface, and which PDB entries show each one.

Answer leakage is the whole difficulty here. For a benchmark pair the agent must never see
the held-out complex, and this endpoint would hand it over directly. Two filters apply:

  * any partner that IS the other protein of the pair under study is dropped whole;
  * a residue is dropped when every PDB entry supporting it is held out. A residue also
    seen in other complexes is kept, and only the entries that are not held out are
    reported as its provenance.

`agent.leakage.guard` then runs over the finished output as a last net. Nothing is inferred
when the filters empty the result: the caller reports `pending` and says the filter did it.
"""
from __future__ import annotations
import json

from . import net

GRAPH_API = "https://www.ebi.ac.uk/pdbe/graph-api/uniprot/interface_residues"


def fetch_payload(accession: str) -> dict:
    """Raw graph-API payload. Raises net.UpstreamUnavailable when PDBe cannot be reached."""
    return json.loads(net.fetch(f"{GRAPH_API}/{accession}", source="PDBe").decode())


def _entries(residue: dict) -> set[str]:
    """Every PDB entry the API offers as evidence for one residue, lowercased."""
    ids = {str(e.get("pdbId", "")).lower()
           for e in (residue.get("interactingPDBEntries") or []) if e.get("pdbId")}
    ids |= {str(x).lower() for x in (residue.get("allPDBEntries") or []) if x}
    return {x for x in ids if x}


def _positions(residue: dict) -> list[int]:
    try:
        start, end = int(residue["startIndex"]), int(residue["endIndex"])
    except (KeyError, TypeError, ValueError):
        return []
    if start < 1 or end < start or end - start > 10_000:
        return []
    return list(range(start, end + 1))


def as_ranges(positions) -> list[list[int]]:
    """Contiguous [start, end] runs, so a face reads as regions rather than a long list."""
    out: list[list[int]] = []
    for p in sorted(set(positions)):
        if out and p == out[-1][1] + 1:
            out[-1][1] = p
        else:
            out.append([p, p])
    return out


def parse(payload: dict, accession: str, *, exclude_accessions=(), banned_pdb_ids=()) -> dict:
    """Partner faces for `accession`, with the two leakage filters applied.

    Returns the kept partners plus a record of exactly what was withheld, so a caller can
    say "the filter emptied this" rather than "there is no data".
    """
    block = (payload or {}).get(accession) or {}
    excluded = {str(a).upper() for a in exclude_accessions if a}
    banned = {str(p).lower() for p in banned_pdb_ids if p}

    partners, dropped_partners = [], 0
    residues_withheld = 0
    for item in block.get("data") or []:
        partner_acc = item.get("accession")
        partner_name = item.get("name") or partner_acc or "unnamed partner"
        if not partner_acc:
            # Without an accession this row cannot be checked against the pair under study.
            # An unidentified partner is dropped rather than shown: the filter's default has
            # to be "withhold", not "assume it is somebody else".
            dropped_partners += 1
            continue
        if str(partner_acc).upper() in excluded:
            dropped_partners += 1                               # the pair under study
            continue
        if str(partner_acc).upper() == accession.upper():
            continue                                            # self-interface row

        kept_positions: set[int] = set()
        kept_entries: set[str] = set()
        for residue in item.get("residues") or []:
            support = _entries(residue)
            allowed = support - banned
            if not allowed:
                # Either every entry showing this residue is held out, or the API listed no
                # entry at all. Both are withheld: a residue with no entry behind it would
                # otherwise be reported as live evidence with an empty provenance list.
                residues_withheld += 1
                continue
            positions = _positions(residue)
            if not positions:
                continue
            kept_positions.update(positions)
            kept_entries.update(allowed)
        if not kept_positions:
            continue
        partners.append({"partner_accession": partner_acc, "partner_name": partner_name,
                         "pdb_ids": sorted(kept_entries),
                         "residues": sorted(kept_positions),
                         "regions": as_ranges(kept_positions),
                         "n_residues": len(kept_positions)})

    partners.sort(key=lambda p: (-p["n_residues"], p["partner_name"]))
    by_residue: dict[int, int] = {}
    for p in partners:
        for r in p["residues"]:
            by_residue[r] = by_residue.get(r, 0) + 1
    recurrent = sorted(r for r, n in by_residue.items() if n >= 2)
    return {
        "sequence_length": block.get("length"),
        "partners": partners,
        "n_partners": len(partners),
        "recurrent_residues": recurrent,
        "recurrent_regions": as_ranges(recurrent),
        # Counts only, never the accessions or PDB ids: the agent must be told that evidence
        # was held back, without being told which complex it was.
        "withheld": {"partners": dropped_partners, "residues": residues_withheld},
    }
