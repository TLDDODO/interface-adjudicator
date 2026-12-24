"""T10 - self-consistency sampling: run a case N times and keep what a majority agreed on.

The idea is the standard one: a single sample from a temperature-0-ish model is still one
draw, and agreement across draws is weak evidence that a residue range is read off the
evidence rather than guessed. The consensus here is per residue, not per answer: a residue
belongs to the consensus when a majority of the samples that answered for that protein
included it, and the reported region is the interval spanning those residues.

This module computes a consensus. It does NOT score it - scoring stays in agent/scoring.py,
untouched, and the caller passes the consensus through the same `score_case` as a single run.
Whether this is worth its cost is a measurement, in results/consistency.md; if it is not, the
step says to delete this file and record that it was tried.
"""
from __future__ import annotations

from collections import Counter

# A residue needs strictly more than this fraction of the answering samples to be kept.
# 0.5 means "a majority"; the step asks for the majority consensus interval.
MAJORITY = 0.5


def _by_accession(regions) -> dict[str, set[int]]:
    """Residues per UniProt accession, read the same way agent/scoring.py reads them."""
    out: dict[str, set[int]] = {}
    for r in regions or []:
        try:
            acc = r["uniprot"]
            lo, hi = int(r["start"]), int(r["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if lo >= 1 and hi >= lo:
            out.setdefault(acc, set()).update(range(lo, hi + 1))
    return out


def consensus_regions(samples: list, majority: float = MAJORITY) -> list[dict]:
    """The majority consensus interval per protein, across N samples of `predicted_regions`.

    A sample that predicted nothing for a protein is not counted in that protein's
    denominator: a run that failed or abstained should not dilute the agreement of the runs
    that answered, and it must not be read as a vote against every residue.
    """
    per_sample = [_by_accession(s) for s in samples]
    accessions = {acc for s in per_sample for acc in s}
    out = []
    for acc in sorted(accessions):
        answering = [s[acc] for s in per_sample if s.get(acc)]
        if not answering:
            continue
        votes = Counter()
        for residues in answering:
            votes.update(residues)
        threshold = majority * len(answering)
        kept = [res for res, n in votes.items() if n > threshold]
        if not kept:
            # Every residue was a minority view. Reporting the union would invent an interval
            # no sample held and no majority supports, so nothing is reported for this protein.
            continue
        out.append({"uniprot": acc, "start": min(kept), "end": max(kept)})
    return out


def agreement(samples: list) -> dict:
    """How much the samples agreed, per protein: the share of the consensus interval's
    residues that every answering sample included."""
    per_sample = [_by_accession(s) for s in samples]
    cons = {r["uniprot"]: set(range(r["start"], r["end"] + 1))
            for r in consensus_regions(samples)}
    out = {}
    for acc, interval in cons.items():
        answering = [s[acc] for s in per_sample if s.get(acc)]
        unanimous = set.intersection(*answering) if answering else set()
        out[acc] = {"samples_answering": len(answering),
                    "consensus_span": len(interval),
                    "unanimous_residues": len(unanimous & interval),
                    "unanimous_fraction": (len(unanimous & interval) / len(interval)
                                           if interval else None)}
    return out
