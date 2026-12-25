# Missed protein-level verdicts (agent arm)

Model `deepseek-chat`, 3 run(s) per case; benchmark generated 2026-12-25T02:34:01Z; this analysis 2026-12-25T04:03:49Z.

**30 protein-level verdicts**, of which **8 missed**. Every verdict below is re-derived from `agent/scoring.py`, not read back from the benchmark, so the numbers and the classes cannot drift apart.

Every re-derived verdict agrees with the one the benchmark recorded.

| class | count | what it means |
|---|---|---|
| `span_exceeded` | 3 | |R| > 2.0 x span(T), whatever the recall |
| `range_shift` | 5 | within the span limit, but recall < 0.5 |
| `no_evidence` | 0 | a well-formed submission with no region for this protein |
| `parse_failure` | 0 | no readable submission for this protein |
| `none` (hit) | 22 | no failure to attribute |

## Every missed verdict

`|R|` is the number of residues predicted (the union of the submitted ranges, which is why a multi-segment prediction is not penalised for the gaps between its segments). `span(T)` is `max(T) - min(T) + 1` of the true interface.

| case | protein | predicted | \|R\| | segs | true interval | T residues | span(T) | recall | \|R\|/span(T) | class |
|---|---|---|---|---|---|---|---|---|---|---|
| cdk2_ccna2 r0 | CCNA2 (`P20248`) | 210-225, 250-254, 270-285, 320-330, 402-423 | 70 | 5 | 173-317 | 42 | 145 | 0.119 ⚠ | 0.48 | `range_shift` |
| cdk2_ccna2 r1 | CCNA2 (`P20248`) | 210-225, 250-285, 320-330 | 63 | 3 | 173-317 | 42 | 145 | 0.238 ⚠ | 0.43 | `range_shift` |
| cdk2_ccna2 r2 | CCNA2 (`P20248`) | 27-33, 48-61, 72-78, 99-104 | 34 | 4 | 173-317 | 42 | 145 | 0.000 ⚠ | 0.23 | `range_shift` |
| pcna_cdn1a r0 | PCNA (`P12004`) | 43-47, 124-129, 250-257 | 19 | 3 | 27-255 | 38 | 229 | 0.447 ⚠ | 0.08 | `range_shift` |
| pcna_cdn1a r1 | PCNA (`P12004`) | 43-47, 124-129, 251-255 | 16 | 3 | 27-255 | 38 | 229 | 0.421 ⚠ | 0.07 | `range_shift` |
| b2cl1_bak r0 | BAK (`Q16611`) | 70-101, 113-137 | 57 | 2 | 72-87 | 15 | 16 | 1.000 | 3.56 ⚠ | `span_exceeded` |
| b2cl1_bak r1 | BAK (`Q16611`) | 74-100, 110-137 | 55 | 2 | 72-87 | 15 | 16 | 0.867 | 3.44 ⚠ | `span_exceeded` |
| b2cl1_bak r2 | BAK (`Q16611`) | 70-89, 92-100, 113-118, 124-134, 180-184 | 51 | 5 | 72-87 | 15 | 16 | 1.000 | 3.19 ⚠ | `span_exceeded` |

## The specific reason, per miss

- **cdk2_ccna2 run 0, CCNA2 (`P20248`)** — `range_shift`: |R|=70 is within the span limit (0.48x), but recall 0.119 < 0.5
- **cdk2_ccna2 run 1, CCNA2 (`P20248`)** — `range_shift`: |R|=63 is within the span limit (0.43x), but recall 0.238 < 0.5
- **cdk2_ccna2 run 2, CCNA2 (`P20248`)** — `range_shift`: |R|=34 is within the span limit (0.23x), but recall 0.000 < 0.5
- **pcna_cdn1a run 0, PCNA (`P12004`)** — `range_shift`: |R|=19 is within the span limit (0.08x), but recall 0.447 < 0.5
- **pcna_cdn1a run 1, PCNA (`P12004`)** — `range_shift`: |R|=16 is within the span limit (0.07x), but recall 0.421 < 0.5
- **b2cl1_bak run 0, BAK (`Q16611`)** — `span_exceeded`: recall 1.000 passes, but |R|=57 is 3.56x span(T)=16 (limit 2.0)
- **b2cl1_bak run 1, BAK (`Q16611`)** — `span_exceeded`: recall 0.867 passes, but |R|=55 is 3.44x span(T)=16 (limit 2.0)
- **b2cl1_bak run 2, BAK (`Q16611`)** — `span_exceeded`: recall 1.000 passes, but |R|=51 is 3.19x span(T)=16 (limit 2.0)

## Where the submitted interval came from

Each missed interval is checked against the live UniProt feature table for that accession — the same table `get_expected_interface_region` hands the agent, labelled "annotations, NOT a known interface". A match means the agent submitted the annotation instead of predicting the contact surface.

| what the interval is | misses |
|---|---|
| does not match the UniProt feature table | 5 |
| spans several UniProt features | 3 |

- **b2cl1_bak r0, BAK** predicted `70-101, 113-137` — spans several UniProt features: `Motif "BH3" 74-88`; `Motif "BH1" 117-136`
- **b2cl1_bak r1, BAK** predicted `74-100, 110-137` — spans several UniProt features: `Motif "BH3" 74-88`; `Motif "BH1" 117-136`
- **b2cl1_bak r2, BAK** predicted `70-89, 92-100, 113-118, 124-134, 180-184` — spans several UniProt features: `Motif "BH3" 74-88`; `Motif "BH1" 117-136`; `Motif "BH2" 169-184`

## Per case

| case | `span_exceeded` | `range_shift` | `no_evidence` | `parse_failure` | `none` |
|---|---|---|---|---|---|
| b2cl1_bak | 3 | 0 | 0 | 0 | 3 |
| cdk2_ccna2 | 0 | 3 | 0 | 0 | 3 |
| mdm2_p53 | 0 | 0 | 0 | 0 | 6 |
| pcna_cdn1a | 0 | 2 | 0 | 0 | 4 |
| rash_raf1 | 0 | 0 | 0 | 0 | 6 |

Reproduce: `python scripts/run_failure_analysis_v2.py --arm agent`

<!-- GENERATED ABOVE THIS LINE; hand-written analysis below is preserved -->
## Are the remaining six fixable? (hand-written, after step 1b)

Two proteins account for all six, each failing in all three runs. Taken one at a time:

### CCNA2 (`P20248`) — not fixable without the evidence that leakage withholds

Recall is **0.119 in all three runs** — 5 of 42 true residues — and the shape is no longer the
problem: runs 0 and 2 submit 210-330, which sits *inside* the true 173-317. The agent is in the
right neighbourhood and picking different residues within it.

What it has to work with: P20248's entire UniProt feature table is two `Region "Disordered"`
entries (26-45, 55-75), which step 1b now marks as not evidence of a binding surface — correctly,
and that is why run 1 still reaching for them scores 0.119 like the others. There is no MD for a
benchmark pair (`md_scores: null`), and the experimental complex and its papers are withheld by
design. Resolving 42 residues scattered over a 145-residue span to better than 50% recall needs
contact data, and the only contact data that exists for this pair is the ground truth.

So this is the benchmark working as intended: a pair where the available evidence does not
determine the answer. Reporting it as a miss is the honest outcome.

### BAK (`Q16611`) — fixable only by supplying the answer or by fitting a threshold

The true interface is 72-87, **span 16**, so the span guard allows at most 32 predicted
residues. Recall is fine (0.400, 0.867, 0.533) — the agent reaches the right residues and then
adds BH1 (109-137), and once BH2. The true answer is, in effect, the BH3 motif alone.

Two ways to close it, both rejected:

1. Tell the agent that BH3 is the binding element of this family. That is the answer, supplied
   from outside the evidence.
2. Cap `|R|` in the submission guard on the general prior that interfaces are small. The cap
   would have to sit between 32 (BAK's limit) and the 37-75 that CCNA2 legitimately submits,
   and would be chosen by looking at these very cases. That is fitting the guard to the
   benchmark.

The remaining gap for BAK is a knowledge gap, not a logic error, and the span guard is doing
exactly what it was approved to do: refusing to credit a prediction nearly four times wider than
the interface, however good its recall.

### What this means for the round

The submission path is fixed and measured: copying a domain annotation has stopped, every
prediction is now multi-segment, and misleading annotations are labelled. The two proteins left
are not submission-format failures, so the round stops here rather than trying other things to
move the number.
