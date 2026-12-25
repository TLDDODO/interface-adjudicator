# Ground truth: PISA -> PDBe graph API

Old: `docs/benchmark_evidence/evidence_pisa_2026-09-26.json` (`pisa-xml`) · New: `docs/benchmark_evidence/evidence.json` (`pdbe-graph-api`)

The scoring rule did not change. `agent/scoring.py` is untouched: RECALL_MIN 0.5, MAX_SPAN_RATIO 2.0, per-protein 0 / 0.5 / 1. Only T changed.

## 1. How each truth interface changed

| case | protein | residues | span(T) | segments | shared | recall of old | precision vs old |
|---|---|---|---|---|---|---|---|
| pcna_cdn1a | P12004 | 38 → 32 (-6) | 229 → 229 (+0) | 13 → 12 (-1) | 32 | 0.8421 | 1.0 |
| pcna_cdn1a | P38936 | 17 → 17 (+0) | 18 → 18 (+0) | 2 → 2 (+0) | 17 | 1.0 | 1.0 |
| b2cl1_bak | Q07817 | 29 → 14 (-15) | 112 → 107 (-5) | 15 → 10 (-5) | 14 | 0.4828 | 1.0 |
| b2cl1_bak | Q16611 | 15 → 12 (-3) | 16 → 16 (+0) | 2 → 4 (+2) | 12 | 0.8 | 1.0 |
| cdk2_ccna2 | P20248 | 42 → 31 (-11) | 145 → 144 (-1) | 16 → 16 (+0) | 31 | 0.7381 | 1.0 |
| cdk2_ccna2 | P24941 | 52 → 38 (-14) | 243 → 242 (-1) | 17 → 16 (-1) | 38 | 0.7308 | 1.0 |
| mdm2_p53 | P04637 | 12 → 11 (-1) | 13 → 13 (+0) | 2 → 3 (+1) | 11 | 0.9167 | 1.0 |
| mdm2_p53 | Q00987 | 26 → 17 (-9) | 80 → 80 (+0) | 14 → 11 (-3) | 17 | 0.6538 | 1.0 |
| rash_raf1 | P01112 | 16 → 12 (-4) | 36 → 21 (-15) | 9 → 6 (-3) | 12 | 0.75 | 1.0 |
| rash_raf1 | P04049 | 17 → 12 (-5) | 34 → 32 (-2) | 6 → 4 (-2) | 12 | 0.7059 | 1.0 |

## 2. The already-submitted predictions, re-scored against the new truth

Same predictions, same scoring rule, different T. No run was repeated.

| case | old truth | new truth |
|---|---|---|
| b2cl1_bak | 0.500 | 0.500 |
| cdk2_ccna2 | 0.500 | 0.500 |
| mdm2_p53 | 1.000 | 1.000 |
| pcna_cdn1a | 0.667 | 0.667 |
| rash_raf1 | 1.000 | 1.000 |
| **overall** | **0.7333** | **0.7333** |

Protein-level hits: 22/30 → 22/30, over 15 recorded runs (benchmark generated 2026-12-25T02:34:01Z).

Reproduce: `python scripts/compare_ground_truth.py`
