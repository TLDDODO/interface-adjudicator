# Missed protein-level verdicts (agent arm)

Model `deepseek-chat`, 3 run(s) per case; benchmark generated 2026-12-25T01:47:03Z; this analysis 2026-12-25T01:54:02Z.

**30 protein-level verdicts**, of which **6 missed**. Every verdict below is re-derived from `agent/scoring.py`, not read back from the benchmark, so the numbers and the classes cannot drift apart.

Every re-derived verdict agrees with the one the benchmark recorded.

| class | count | what it means |
|---|---|---|
| `span_exceeded` | 3 | |R| > 2.0 x span(T), whatever the recall |
| `range_shift` | 3 | within the span limit, but recall < 0.5 |
| `no_evidence` | 0 | a well-formed submission with no region for this protein |
| `parse_failure` | 0 | no readable submission for this protein |
| `none` (hit) | 24 | no failure to attribute |

## Every missed verdict

`|R|` is the number of residues predicted (the union of the submitted ranges, which is why a multi-segment prediction is not penalised for the gaps between its segments). `span(T)` is `max(T) - min(T) + 1` of the true interface.

| case | protein | predicted | \|R\| | segs | true interval | T residues | span(T) | recall | \|R\|/span(T) | class |
|---|---|---|---|---|---|---|---|---|---|---|
| cdk2_ccna2 r0 | CCNA2 (`P20248`) | 210-225, 250-254, 270-285, 320-330 | 48 | 4 | 173-317 | 42 | 145 | 0.119 ⚠ | 0.33 | `range_shift` |
| cdk2_ccna2 r1 | CCNA2 (`P20248`) | 27-33, 48-52, 59-61, 72-78, 99-104, 178-186 | 37 | 6 | 173-317 | 42 | 145 | 0.119 ⚠ | 0.26 | `range_shift` |
| cdk2_ccna2 r2 | CCNA2 (`P20248`) | 210-225, 245-254, 270-285, 320-330, 402-423 | 75 | 5 | 173-317 | 42 | 145 | 0.119 ⚠ | 0.52 | `range_shift` |
| b2cl1_bak r0 | BAK (`Q16611`) | 81-100, 110-134 | 45 | 2 | 72-87 | 15 | 16 | 0.400 ⚠ | 2.81 ⚠ | `span_exceeded` |
| b2cl1_bak r1 | BAK (`Q16611`) | 74-101, 109-137 | 57 | 2 | 72-87 | 15 | 16 | 0.867 | 3.56 ⚠ | `span_exceeded` |
| b2cl1_bak r2 | BAK (`Q16611`) | 78-86, 89-100, 113-118, 124-130, 134-134 | 35 | 5 | 72-87 | 15 | 16 | 0.533 | 2.19 ⚠ | `span_exceeded` |

## The specific reason, per miss

- **cdk2_ccna2 run 0, CCNA2 (`P20248`)** — `range_shift`: |R|=48 is within the span limit (0.33x), but recall 0.119 < 0.5
- **cdk2_ccna2 run 1, CCNA2 (`P20248`)** — `range_shift`: |R|=37 is within the span limit (0.26x), but recall 0.119 < 0.5
- **cdk2_ccna2 run 2, CCNA2 (`P20248`)** — `range_shift`: |R|=75 is within the span limit (0.52x), but recall 0.119 < 0.5
- **b2cl1_bak run 0, BAK (`Q16611`)** — `span_exceeded`: both guards failed: |R|=45 is 2.81x span(T)=16 (limit 2.0) and recall 0.400 < 0.5
- **b2cl1_bak run 1, BAK (`Q16611`)** — `span_exceeded`: recall 0.867 passes, but |R|=57 is 3.56x span(T)=16 (limit 2.0)
- **b2cl1_bak run 2, BAK (`Q16611`)** — `span_exceeded`: recall 0.533 passes, but |R|=35 is 2.19x span(T)=16 (limit 2.0)

## Where the submitted interval came from

Each missed interval is checked against the live UniProt feature table for that accession — the same table `get_expected_interface_region` hands the agent, labelled "annotations, NOT a known interface". A match means the agent submitted the annotation instead of predicting the contact surface.

| what the interval is | misses |
|---|---|
| does not match the UniProt feature table | 5 |
| spans several UniProt features | 1 |

- **b2cl1_bak r1, BAK** predicted `74-101, 109-137` — spans several UniProt features: `Motif "BH3" 74-88`; `Motif "BH1" 117-136`

## Per case

| case | `span_exceeded` | `range_shift` | `no_evidence` | `parse_failure` | `none` |
|---|---|---|---|---|---|
| b2cl1_bak | 3 | 0 | 0 | 0 | 3 |
| cdk2_ccna2 | 0 | 3 | 0 | 0 | 3 |
| mdm2_p53 | 0 | 0 | 0 | 0 | 6 |
| pcna_cdn1a | 0 | 0 | 0 | 0 | 6 |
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
