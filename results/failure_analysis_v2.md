# Missed protein-level verdicts (agent arm)

Model `deepseek-chat`, 3 run(s) per case; benchmark generated 2026-12-25T01:36:38Z; this analysis 2026-12-25T01:42:25Z.

**30 protein-level verdicts**, of which **10 missed**. Every verdict below is re-derived from `agent/scoring.py`, not read back from the benchmark, so the numbers and the classes cannot drift apart.

Every re-derived verdict agrees with the one the benchmark recorded.

| class | count | what it means |
|---|---|---|
| `span_exceeded` | 3 | |R| > 2.0 x span(T), whatever the recall |
| `range_shift` | 7 | within the span limit, but recall < 0.5 |
| `no_evidence` | 0 | a well-formed submission with no region for this protein |
| `parse_failure` | 0 | no readable submission for this protein |
| `none` (hit) | 20 | no failure to attribute |

## Every missed verdict

`|R|` is the number of residues predicted (the union of the submitted ranges, which is why a multi-segment prediction is not penalised for the gaps between its segments). `span(T)` is `max(T) - min(T) + 1` of the true interface.

| case | protein | predicted | \|R\| | segs | true interval | T residues | span(T) | recall | \|R\|/span(T) | class |
|---|---|---|---|---|---|---|---|---|---|---|
| cdk2_ccna2 r0 | CCNA2 (`P20248`) | 178-186, 245-285 | 50 | 2 | 173-317 | 42 | 145 | 0.357 ⚠ | 0.34 | `range_shift` |
| cdk2_ccna2 r1 | CCNA2 (`P20248`) | 27-33, 48-61, 72-78, 99-104, 178-186 | 43 | 5 | 173-317 | 42 | 145 | 0.119 ⚠ | 0.30 | `range_shift` |
| cdk2_ccna2 r2 | CCNA2 (`P20248`) | 27-33, 48-61, 72-81, 99-104 | 37 | 4 | 173-317 | 42 | 145 | 0.000 ⚠ | 0.26 | `range_shift` |
| pcna_cdn1a r0 | PCNA (`P12004`) | 41-47, 126-129, 232-234, 252-256 | 19 | 4 | 27-255 | 38 | 229 | 0.421 ⚠ | 0.08 | `range_shift` |
| pcna_cdn1a r1 | PCNA (`P12004`) | 40-47, 124-129, 250-259 | 24 | 3 | 27-255 | 38 | 229 | 0.474 ⚠ | 0.10 | `range_shift` |
| pcna_cdn1a r2 | PCNA (`P12004`) | 43-47, 126-129, 251-256 | 15 | 3 | 27-255 | 38 | 229 | 0.368 ⚠ | 0.07 | `range_shift` |
| rash_raf1 r1 | RASH (`P01112`) | 36-41, 61-76 | 22 | 2 | 21-56 | 16 | 36 | 0.375 ⚠ | 0.61 | `range_shift` |
| b2cl1_bak r0 | BAK (`Q16611`) | 68-100, 110-137, 180-185 | 67 | 3 | 72-87 | 15 | 16 | 1.000 | 4.19 ⚠ | `span_exceeded` |
| b2cl1_bak r1 | BAK (`Q16611`) | 70-101, 180-185 | 38 | 2 | 72-87 | 15 | 16 | 1.000 | 2.38 ⚠ | `span_exceeded` |
| b2cl1_bak r2 | BAK (`Q16611`) | 68-101, 109-137, 180-185 | 69 | 3 | 72-87 | 15 | 16 | 1.000 | 4.31 ⚠ | `span_exceeded` |

## The specific reason, per miss

- **cdk2_ccna2 run 0, CCNA2 (`P20248`)** — `range_shift`: |R|=50 is within the span limit (0.34x), but recall 0.357 < 0.5
- **cdk2_ccna2 run 1, CCNA2 (`P20248`)** — `range_shift`: |R|=43 is within the span limit (0.30x), but recall 0.119 < 0.5
- **cdk2_ccna2 run 2, CCNA2 (`P20248`)** — `range_shift`: |R|=37 is within the span limit (0.26x), but recall 0.000 < 0.5
- **pcna_cdn1a run 0, PCNA (`P12004`)** — `range_shift`: |R|=19 is within the span limit (0.08x), but recall 0.421 < 0.5
- **pcna_cdn1a run 1, PCNA (`P12004`)** — `range_shift`: |R|=24 is within the span limit (0.10x), but recall 0.474 < 0.5
- **pcna_cdn1a run 2, PCNA (`P12004`)** — `range_shift`: |R|=15 is within the span limit (0.07x), but recall 0.368 < 0.5
- **rash_raf1 run 1, RASH (`P01112`)** — `range_shift`: |R|=22 is within the span limit (0.61x), but recall 0.375 < 0.5
- **b2cl1_bak run 0, BAK (`Q16611`)** — `span_exceeded`: recall 1.000 passes, but |R|=67 is 4.19x span(T)=16 (limit 2.0)
- **b2cl1_bak run 1, BAK (`Q16611`)** — `span_exceeded`: recall 1.000 passes, but |R|=38 is 2.38x span(T)=16 (limit 2.0)
- **b2cl1_bak run 2, BAK (`Q16611`)** — `span_exceeded`: recall 1.000 passes, but |R|=69 is 4.31x span(T)=16 (limit 2.0)

## Where the submitted interval came from

Each missed interval is checked against the live UniProt feature table for that accession — the same table `get_expected_interface_region` hands the agent, labelled "annotations, NOT a known interface". A match means the agent submitted the annotation instead of predicting the contact surface.

| what the interval is | misses |
|---|---|
| does not match the UniProt feature table | 7 |
| spans several UniProt features | 3 |

- **b2cl1_bak r0, BAK** predicted `68-100, 110-137, 180-185` — spans several UniProt features: `Motif "BH3" 74-88`; `Motif "BH1" 117-136`; `Motif "BH2" 169-184`
- **b2cl1_bak r1, BAK** predicted `70-101, 180-185` — spans several UniProt features: `Motif "BH3" 74-88`; `Motif "BH1" 117-136`; `Motif "BH2" 169-184`
- **b2cl1_bak r2, BAK** predicted `68-101, 109-137, 180-185` — spans several UniProt features: `Motif "BH3" 74-88`; `Motif "BH1" 117-136`; `Motif "BH2" 169-184`

## Per case

| case | `span_exceeded` | `range_shift` | `no_evidence` | `parse_failure` | `none` |
|---|---|---|---|---|---|
| b2cl1_bak | 3 | 0 | 0 | 0 | 3 |
| cdk2_ccna2 | 0 | 3 | 0 | 0 | 3 |
| mdm2_p53 | 0 | 0 | 0 | 0 | 6 |
| pcna_cdn1a | 0 | 3 | 0 | 0 | 3 |
| rash_raf1 | 0 | 1 | 0 | 0 | 5 |

Reproduce: `python scripts/run_failure_analysis_v2.py --arm agent`
