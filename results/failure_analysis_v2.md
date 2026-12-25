# Missed protein-level verdicts (agent arm)

Model `deepseek-chat`, 3 run(s) per case; benchmark generated 2026-12-25T00:04:15Z; this analysis 2026-12-25T01:28:22Z.

**30 protein-level verdicts**, of which **9 missed**. Every verdict below is re-derived from `agent/scoring.py`, not read back from the benchmark, so the numbers and the classes cannot drift apart.

Every re-derived verdict agrees with the one the benchmark recorded.

| class | count | what it means |
|---|---|---|
| `span_exceeded` | 5 | |R| > 2.0 x span(T), whatever the recall |
| `range_shift` | 4 | within the span limit, but recall < 0.5 |
| `no_evidence` | 0 | a well-formed submission with no region for this protein |
| `parse_failure` | 0 | no readable submission for this protein |
| `none` (hit) | 21 | no failure to attribute |

## Every missed verdict

`|R|` is the number of residues predicted (the union of the submitted ranges, which is why a multi-segment prediction is not penalised for the gaps between its segments). `span(T)` is `max(T) - min(T) + 1` of the true interface.

| case | protein | predicted | \|R\| | segs | true interval | T residues | span(T) | recall | \|R\|/span(T) | class |
|---|---|---|---|---|---|---|---|---|---|---|
| cdk2_ccna2 r1 | CCNA2 (`P20248`) | 185-289 | 105 | 1 | 173-317 | 42 | 145 | 0.405 ⚠ | 0.72 | `range_shift` |
| cdk2_ccna2 r2 | CCNA2 (`P20248`) | 27-104 | 78 | 1 | 173-317 | 42 | 145 | 0.000 ⚠ | 0.54 | `range_shift` |
| pcna_cdn1a r1 | PCNA (`P12004`) | 119-133 | 15 | 1 | 27-255 | 38 | 229 | 0.342 ⚠ | 0.07 | `range_shift` |
| rash_raf1 r1 | RASH (`P01112`) | 32-40 | 9 | 1 | 21-56 | 16 | 36 | 0.438 ⚠ | 0.25 | `range_shift` |
| b2cl1_bak r0 | BAK (`Q16611`) | 70-137 | 68 | 1 | 72-87 | 15 | 16 | 1.000 | 4.25 ⚠ | `span_exceeded` |
| b2cl1_bak r2 | BAK (`Q16611`) | 74-185 | 112 | 1 | 72-87 | 15 | 16 | 0.867 | 7.00 ⚠ | `span_exceeded` |
| rash_raf1 r0 | RAF1 (`P04049`) | 56-131 | 76 | 1 | 57-90 | 17 | 34 | 1.000 | 2.23 ⚠ | `span_exceeded` |
| rash_raf1 r1 | RAF1 (`P04049`) | 56-131 | 76 | 1 | 57-90 | 17 | 34 | 1.000 | 2.23 ⚠ | `span_exceeded` |
| rash_raf1 r2 | RAF1 (`P04049`) | 56-131 | 76 | 1 | 57-90 | 17 | 34 | 1.000 | 2.23 ⚠ | `span_exceeded` |

## The specific reason, per miss

- **cdk2_ccna2 run 1, CCNA2 (`P20248`)** — `range_shift`: |R|=105 is within the span limit (0.72x), but recall 0.405 < 0.5
- **cdk2_ccna2 run 2, CCNA2 (`P20248`)** — `range_shift`: |R|=78 is within the span limit (0.54x), but recall 0.000 < 0.5
- **pcna_cdn1a run 1, PCNA (`P12004`)** — `range_shift`: |R|=15 is within the span limit (0.07x), but recall 0.342 < 0.5
- **rash_raf1 run 1, RASH (`P01112`)** — `range_shift`: |R|=9 is within the span limit (0.25x), but recall 0.438 < 0.5
- **b2cl1_bak run 0, BAK (`Q16611`)** — `span_exceeded`: recall 1.000 passes, but |R|=68 is 4.25x span(T)=16 (limit 2.0)
- **b2cl1_bak run 2, BAK (`Q16611`)** — `span_exceeded`: recall 0.867 passes, but |R|=112 is 7.00x span(T)=16 (limit 2.0)
- **rash_raf1 run 0, RAF1 (`P04049`)** — `span_exceeded`: recall 1.000 passes, but |R|=76 is 2.24x span(T)=34 (limit 2.0)
- **rash_raf1 run 1, RAF1 (`P04049`)** — `span_exceeded`: recall 1.000 passes, but |R|=76 is 2.24x span(T)=34 (limit 2.0)
- **rash_raf1 run 2, RAF1 (`P04049`)** — `span_exceeded`: recall 1.000 passes, but |R|=76 is 2.24x span(T)=34 (limit 2.0)

## Where the submitted interval came from

Each missed interval is checked against the live UniProt feature table for that accession — the same table `get_expected_interface_region` hands the agent, labelled "annotations, NOT a known interface". A match means the agent submitted the annotation instead of predicting the contact surface.

| what the interval is | misses |
|---|---|
| copied a UniProt feature range verbatim | 4 |
| does not match the UniProt feature table | 3 |
| spans several UniProt features | 2 |

- **rash_raf1 r1, RASH** predicted `32-40` — copied a UniProt feature range verbatim: `Motif "Effector region" 32-40`
- **b2cl1_bak r0, BAK** predicted `70-137` — spans several UniProt features: `Motif "BH3" 74-88`; `Motif "BH1" 117-136`
- **b2cl1_bak r2, BAK** predicted `74-185` — spans several UniProt features: `Motif "BH3" 74-88`; `Motif "BH1" 117-136`; `Motif "BH2" 169-184`
- **rash_raf1 r0, RAF1** predicted `56-131` — copied a UniProt feature range verbatim: `Domain "RBD" 56-131`
- **rash_raf1 r1, RAF1** predicted `56-131` — copied a UniProt feature range verbatim: `Domain "RBD" 56-131`
- **rash_raf1 r2, RAF1** predicted `56-131` — copied a UniProt feature range verbatim: `Domain "RBD" 56-131`

## Per case

| case | `span_exceeded` | `range_shift` | `no_evidence` | `parse_failure` | `none` |
|---|---|---|---|---|---|
| b2cl1_bak | 2 | 0 | 0 | 0 | 4 |
| cdk2_ccna2 | 0 | 2 | 0 | 0 | 4 |
| mdm2_p53 | 0 | 0 | 0 | 0 | 6 |
| pcna_cdn1a | 0 | 1 | 0 | 0 | 5 |
| rash_raf1 | 3 | 1 | 0 | 0 | 2 |

Reproduce: `python scripts/run_failure_analysis_v2.py --arm agent`
