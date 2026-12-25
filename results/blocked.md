
## 2026-12-25 — the 25-case expansion stopped at S2, two blockers

### B1. DeepSeek balance is about a third of what this round needs

Estimated from measured per-run cost in `results/benchmark.json`
(`$0.00722/agent run`, `$0.000059/baseline run`):

| step | agent runs | baseline runs | cost |
|---|---|---|---|
| S3 smoke 25x1 | 25 | 25 | $0.182 |
| S4 main 25x3 | 75 | 75 | $0.546 |
| S5a debate off | 75 | 0 | $0.542 |
| S5b partner off | 75 | 0 | $0.542 |
| S5c no-vector | 75 | 0 | $0.542 |
| S5c no-rerank | 75 | 0 | $0.542 |
| S5d resubmit off | 75 | 0 | $0.542 |
| **total** | **475** | **100** | **$3.437** |

Balance at the time of checking, from `GET https://api.deepseek.com/user/balance`:
**CNY 8.29**, USD 0.00 — roughly $1.15, about a third of the $3.44 needed. Estimated wall
clock at the measured throughput: ~75 min.

Per the instruction for this round, the LLM-heavy steps were not started. The steps that
cost nothing were done instead: S1 (the selection rule) and the S2 selector.

### B2. PISA's XML API is gone, so the ground-truth method cannot be re-run at all

`https://www.ebi.ac.uk/pdbe/pisa/cgi-bin/interfaces.pisa?<pdb>` now returns an Angular
single-page application, not XML. This is not specific to new entries - it returns the same
HTML for **4g0n**, one of the five cases already in the benchmark. So
`docs/benchmark_evidence/build_evidence.py`, which produced every existing ground truth,
cannot run today for any case, old or new. 10 of the first 121 candidates failed with
`ParseError: syntax error: line 1, column 0` for this reason.

**Second route, found and measured:** the PDBe graph API,
`https://www.ebi.ac.uk/pdbe/graph-api/uniprot/interface_residues/<acc>`, already used by
`agent/partners.py`. It returns interface residues in UniProt numbering per partner, with
the PDB entries that show each one. Measured against the committed PISA ground truth,
restricted to the ground-truth entry:

| case | protein | PISA (truth) | graph API | shared | recall | precision |
|---|---|---|---|---|---|---|
| 4G0N | P01112 | 16 | 12 | 12 | 0.75 | 1.00 |
| 4G0N | P04049 | 17 | 12 | 12 | 0.71 | 1.00 |
| 1YCR | Q00987 | 26 | 17 | 17 | 0.65 | 1.00 |
| 1YCR | P04637 | 12 | 11 | 11 | 0.92 | 1.00 |

Precision is 1.00 in every case: the graph API's set is a **strict subset** of PISA's,
covering 65-92% of it. It is a stricter contact definition, not a conflicting one.

**Why this is not mine to decide.** The rule for this round says new cases' ground truth is
built by exactly the script that built the existing five. That is now impossible, and the
three ways forward each cost something a red line protects:

1. **Graph API for the 20 new cases only.** The 25 would then not share one ground-truth
   method: new cases get smaller `T`, so `span(T)` is smaller and the `2x span` cap is
   tighter - the new cases would be systematically harder than the old five, and a 25-case
   score would be an average over two different measuring sticks.
2. **Re-derive all 25 from the graph API.** Consistent across the set, but it changes the
   existing five's ground truth, so their scores move for a reason that has nothing to do
   with the agent. It also voids the 0.80 -> 0.733 comparison this project has been tracking
   and rewrites a ground truth that §9 of the design doc fixes.
3. **Compute contacts from mmCIF coordinates at a distance cutoff.** A third method again,
   and one this repo has never used.

Option 2 is the only one that leaves the benchmark internally consistent, and it is also the
one that rewrites committed ground truth. That is a call for the owner.

**What did work:** every other part of the selection rule executed. Over the first 121
candidate entries in PDB-ID ascending order the walk rejected 107 for not having exactly two
distinct UniProt accessions, 2 for not being reviewed human entries, and 1 for being a pair
already in the benchmark - the exclusions behave as §11.3 specifies. Only the interface
criteria (e) and (f) could not be evaluated.

### Decision (owner, 2026-12-25): hold the expansion, wait for PISA

The owner chose to keep the 5-case benchmark and wait, rather than change the ground-truth
method. So none of the three options above was taken, no case was added, and the existing
five keep their committed PISA ground truth.

What is left ready for when PISA returns, or when `build_evidence.py` is re-run on the
owner's own machine (where the existing ground truth was produced in the first place):

- `docs/benchmark_design.md` §11, the selection rule, committed before any candidate was
  looked at.
- `scripts/select_benchmark_cases.py`, which executes it. Every criterion except the two
  interface ones (e, f) is known to work against live PDBe and UniProt.
- `tests/test_case_selection.py`, 13 tests pinning the rule's implementation offline so it
  cannot drift while it waits: accession normalisation, every threshold, that all five
  existing cases pass every threshold, that the walk sorts by `pdb_id asc`, that an entry's
  entity rows are grouped, and that no rejection reason mentions a score.

Nothing else in the round's plan (S3-S8) was started: all of it needed the new cases.
