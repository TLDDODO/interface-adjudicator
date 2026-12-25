# Benchmark design (S4, design document only)

> Status: **approved by the human (GATE passed, 2026-09-26)**. This file is a design; it changed no code.
> Every UniProt / PDB / PMID, interface residue and count in this document comes from real API calls run on 2026-09-26 on the human's local computer (Windows).
> The calls were made by the committed script `docs/benchmark_evidence/build_evidence.py`; its raw derived results are committed as `docs/benchmark_evidence/evidence.json` (including the residue-name check, dropped residues, co-complex entries with their PMIDs, and the literature searches). The numbers here are copied from that file and can be re-run and checked. The list of calls is in Appendix A.

## 1. Purpose

v1 was evaluated on one case only (n=1). v2 has to report accuracy on 5 protein pairs whose complexes have been solved experimentally: the agent sees only evidence that **does not contain the answer**, predicts which region the interface is in, and the prediction is compared with the interface that PDBe reports for that complex.

## 2. The five protein pairs

**Interface (current definition, since 2026-12-25).** The residues that the **PDBe graph
API** reports as forming the interface between the two proteins in that entry
(`/pdbe/graph-api/uniprot/interface_residues/<accession>`, filtered to the ground-truth PDB
id). They arrive **already in UniProt numbering**, so no SIFTS conversion is involved. Each
residue's three-letter code is still checked against the UniProt sequence, and a residue whose
code does not match the sequence at that position is dropped and reported
(`dropped_name_mismatch`), exactly as Appendix A-4 describes.

**Interface (definition until 2026-12-25, kept for provenance).** The residues with buried
surface area (bsa) > 0 in the **largest interface connecting the two chains**, as reported for
that entry by the PISA service hosted at PDBe (Appendix A-3). Residue numbers were converted
to **UniProt numbering** with the PDBe SIFTS mapping (Appendix A-2), and each residue's
three-letter name was checked against the UniProt sequence (Appendix A-4). That evidence file
is committed as `docs/benchmark_evidence/evidence_pisa_2026-09-26.json`.

**Why it changed.** PISA's XML service
(`https://www.ebi.ac.uk/pdbe/pisa/cgi-bin/interfaces.pisa?<pdb>`) now returns an Angular
single-page application instead of XML, for **every** entry including the five already in this
benchmark. The script that produced every committed ground truth therefore cannot run at all -
this is not a limitation that applies only to new cases. `--pisa` keeps the old path runnable
if the service returns; it is never taken automatically.

**What the change did to the truth** (all figures from `scripts/compare_ground_truth.py`,
which reads both evidence files; reproduce with `python scripts/compare_ground_truth.py`):

| case | protein | residues | span(T) | segments | precision vs old |
|---|---|---|---|---|---|
| cdk2_ccna2 | P24941 | 52 → 38 | 243 → 242 | 17 → 16 | 1.00 |
| cdk2_ccna2 | P20248 | 42 → 31 | 145 → 144 | 16 → 16 | 1.00 |
| rash_raf1 | P01112 | 16 → 12 | 36 → 21 | 9 → 6 | 1.00 |
| rash_raf1 | P04049 | 17 → 12 | 34 → 32 | 6 → 4 | 1.00 |
| mdm2_p53 | Q00987 | 26 → 17 | 80 → 80 | 14 → 11 | 1.00 |
| mdm2_p53 | P04637 | 12 → 11 | 13 → 13 | 2 → 3 | 1.00 |
| b2cl1_bak | Q07817 | 29 → 14 | 112 → 107 | 15 → 10 | 1.00 |
| b2cl1_bak | Q16611 | 15 → 12 | 16 → 16 | 2 → 4 | 1.00 |
| pcna_cdn1a | P12004 | 38 → 32 | 229 → 229 | 13 → 12 | 1.00 |
| pcna_cdn1a | P38936 | 17 → 17 | 18 → 18 | 2 → 2 | 1.00 |

Precision against the old truth is **1.00 on every one of the ten protein sides**: the new sets
are a strict subset of the old ones, so the graph API applies a **stricter** contact criterion
than bsa > 0, not a conflicting one. 68 of 264 truth residues are gone (26%). `span(T)`, which
is what the 2× span cap in §4 is measured against, barely moves — nine sides change by 0 to −5.

**What it did to the scores: nothing.** Re-scoring the already-submitted predictions from
`results/benchmark.json` against the new truth, with `agent/scoring.py` untouched and no run
repeated, gives **0.7333 → 0.7333** and **22/30 → 22/30** protein-level hits, and **none of the
30 protein verdicts changed** — this is not two changes cancelling out. Recall is taken against
the smaller T, and the residues the graph API drops are not the ones that decided any verdict.

**What the new source does not provide.** No interface area and no PISA interface id; both are
`null` on a graph-built case. Selection criterion (e) of §11.2 (interface area ≥ 500 Å²)
therefore **cannot be evaluated from the current source**, and `scripts/select_benchmark_cases.py`
still computes criteria (e) and (f) through the retired PISA path. §11 is deliberately **not**
amended for this: §11 requires any rule change to be its own commit with a stated reason and a
re-run of the whole selection, and the expansion is parked (`results/blocked.md`). The gap is
pinned by `tests/test_case_selection.py::test_the_area_criterion_is_unevaluable_under_the_graph_api`
so it cannot be forgotten.

| # | Protein A | Protein B | Ground-truth PDB | Method / resolution | PISA interface (id / area Å²) | Chain A / chain B |
|---|---|---|---|---|---|---|
| 1 | CDK2 `P24941` | Cyclin-A2 `P20248` | `1FIN` | X-ray / 2.3 Å | 1 / 1697.5 | A / B |
| 2 | HRas `P01112` | RAF1 `P04049` | `4G0N` | X-ray / 2.45 Å | 2 / 614.0 | A / B |
| 3 | MDM2 `Q00987` | p53 `P04637` | `1YCR` | X-ray / 2.6 Å | 1 / 722.4 | A / B |
| 4 | Bcl-xL (BCL2L1) `Q07817` | BAK `Q16611` | `1BXL` | solution NMR | 1 / 865.7 | A / B |
| 5 | PCNA `P12004` | p21 (CDKN1A) `P38936` | `1AXC` | X-ray / 2.6 Å | 1 / 1087.5 | C / D |

### Ground-truth interfaces (UniProt numbering)

**1. CDK2–Cyclin A2 (1FIN)**
- CDK2 (52 residues, range 37–279): 37–46, 49, 50, 52–54, 56, 57, 69, 71–73, 76, 116, 119–122, 124, 126, 150–159, 162, 179–183, 271, 272, 274, 276–279
- Cyclin-A2 (42 residues, range 173–317): 173–178, 181, 182, 185, 186, 189, 228, 230, 263, 266–272, 274, 275, 288, 289, 292, 293, 295, 296, 299, 300, 303–309, 312, 313, 316, 317
- UniProt annotation: CDK2 `Protein kinase` 4–286 (covers 52/52); no UniProt Domain/Region/Motif feature overlaps the interface residues of Cyclin-A2 (in `evidence.json` the `features` of that protein are empty; its list of non-Disordered features `all_features_non_disordered` is also empty, and there are 2 Disordered features).

**2. HRas–RAF1 (4G0N)**
- HRas (16 residues, range 21–56): 21, 24, 25, 27, 29, 31, 33, 34, 36–41, 54, 56
- RAF1 (17 residues, range 57–90): 57, 59, 64–71, 73, 84, 85, 87–90
- UniProt annotation: RAF1 `RBD` 56–131 (covers 17/17); HRas `Effector region` 32–40 (covers 7/16).

**3. MDM2–p53 (1YCR)**
- MDM2 (26 residues, range 25–104): 25, 26, 49–51, 54, 55, 57, 58, 61, 62, 67, 70–73, 75, 86, 91, 93, 94, 96, 99, 100, 103, 104
- p53 (12 residues, range 17–29): 17–20, 22–29
- UniProt annotation: MDM2 `SWIB/MDM2` 26–109 (covers 25/26); p53 `TADI` 17–25 (covers 8/12), `Transcription activation (acidic)` 1–44 (covers 12/12).

**4. Bcl-xL–BAK (1BXL)**
- Bcl-xL (29 residues, range 93–204): 93, 96, 97, 100, 101, 104, 105, 107, 108, 111, 112, 125, 126, 129, 130, 132, 136–139, 141, 142, 146, 194, 195, 199, 200, 203, 204
- BAK (15 residues, range 72–87): 72–82, 84–87
- UniProt annotation: BAK `BH3` 74–88 (covers 13/15); Bcl-xL has no single dominant domain (BH3 4, BH1 10, BH2 2, together fewer than all 29).
- 1 residue was dropped: chain A position 210 is named LEU in the PDB, but UniProt has F at that position (the names disagree, so it cannot be used as ground truth).

**5. PCNA–p21 (1AXC)**
- PCNA (38 residues, range 27–255): 27, 29, 40, 43–47, 67–69, 96, 97, 118–129, 131, 133, 208, 211, 232–234, 250–255
- p21 (17 residues, range 143–160): 143–148, 150–160
- UniProt annotation: p21 `PIP-box K+4 motif` 140–164 (covers 17/17); PCNA has no Domain annotation (only the Region `Interaction with NUDT15` 7–100, covering 13/38).

### Why these five pairs (stated honestly)

- Each pair has a real experimental complex, and the UniProt feature table or the literature leaves the agent usable clues.
- The difficulty is graded: for #2, #3 and #5 one side has a direct UniProt domain/motif annotation (easier); for #1 the Cyclin-A2 side has **no** domain annotation, so it has to be inferred from literature/structure (harder).
- The types differ: domain–domain (#1), domain–domain (#2), domain–short peptide (#3, #4, #5).
- **Note**: with n=5 a single case is 20%, so the confidence interval of the accuracy will be wide; the result can only be read as a trend and must not be claimed statistically significant.
- Using the UniProt feature table makes some cases easier. This is deliberate ("domain annotations the agent can use"), but the report has to say so.

## 3. What the agent will see (with the kind of source)

| Evidence | Behaviour in a benchmark case |
|---|---|
| UniProt sequence + feature table (Domain/Region/Motif) | live. The UniProt Subunit and other annotation text and the cross-references are **not** provided (they can name the complex directly). Checked (`ground_truth_pdb_id_in_uniprot` for each protein in `evidence.json`): the ground-truth PDB ID appears neither in the feature table nor in the comments; but it **does** appear in the cross-references (uniProtKBCrossReferences), so the cross-references must not be shown to the agent (Appendix A-5). |
| PDBe structure list (`fetch_structures`) | live, but **with every entry that contains both proteins filtered out** (see §5), leaving only structures of a single protein or with other partners. |
| PubMed literature (`search_literature`) | live, but **with the publications of every PDB entry that contains both proteins filtered out** (see §5). |
| MD contact occupancy | `pending` (no MD was run for these pairs). |
| AlphaFold-Multimer / HADDOCK / PISA predictions | `pending`. **PISA must stay pending**: PISA is the source of the ground truth, so opening it would leak the answer. |
| Debate (MD advocate vs NMR advocate) | there is no MD evidence and no NMR conflict to argue about; no debate is convened in the benchmark, only the agent's interface judgement is assessed. |

Compared with FAT10–MAD2 the agent lacks: MD trajectory evidence, a local score file, and a hand-verified NMR/literature conclusion (FAT10's UBL1 6–81 is a manually verified prior). So the benchmark tests "can the interface be located from sequence annotations + structures + literature alone", **not** the ability to detect contradictions. The FAT10–MAD2 case is kept separately, and its conclusion — "the MD interface is in the C-terminal region vs the literature/NMR UBL1 6–81" — and its wording are unchanged.

## 4. Scoring rule

For each side of each protein pair (protein A, protein B) the agent submits a predicted interface region R (a residue interval or a set of residues, UniProt numbering). T is the ground-truth interface residue set of that side (§2).

1. **Region hit (primary metric, 0/1)**: both of the following hold
   - recall ≥ 50%: `|R ∩ T| / |T| ≥ 0.5`;
   - no cheating with "the whole chain": the length covered by R ≤ 2 × the span of T (max of T − min of T + 1).
2. **Residue overlap (secondary metric)**: F1 and Jaccard of R against T (only computed when the agent gives a residue set).
3. **Case score** = the mean of the region hits of the two sides (0, 0.5 or 1).
4. **Overall accuracy** = the mean of the case scores over all cases and all runs.
5. **Stability**: for the same case over several runs, the fraction of runs whose region-hit result agrees (for the S6 report).

The thresholds (50%, 2× span) are design choices, not fitted to data; please confirm or change them when approving. The scoring code is implemented in S6, and the numbers in the report are copied only from `results/benchmark.json`.

## 5. Preventing answer leakage

1. **Structure filter (filter by "contains both proteins" as a whole, not just block the ground-truth ID)**: for each benchmark pair, filter out every PDBe entry that maps to both UniProt accessions. This is necessary: see the table below; one protein pair often has several complex entries, and blocking only the ground-truth ID would leak through the others.

   | Pair | Number of PDBe entries containing both proteins |
   |---|---|
   | CDK2–Cyclin A2 | 111 |
   | HRas–RAF1 | 6 (`3KUD` `4G0N` `4G3X` `6NTC` `6NTD` `7JHP`) |
   | MDM2–p53 | 2 (`1YCR` `4HFZ`) |
   | Bcl-xL–BAK | 3 (`1BXL` `2LP8` `5FMK`) |
   | PCNA–p21 | 6 (`1AXC` `4RJF` `5E0U` `6CBI` `7KQ0` `7KQ1`) |

   The filter set is built **at run time** from PDBe (one query per protein, then the intersection) and is not hard-coded, so nothing is missed.
2. **Literature filter**: take the PMIDs of the publications registered at PDBe for those entries (57 / 4 / 2 / 3 / 5 of them, in the order of the table above) and remove them from the `search_literature` results. **Shown to be necessary by a real search**: for HRas–RAF1 the query "HRAS RAF1 interaction binding domain" returns, among its first 5 hits, PMID `34356620` (a crystal-structure paper on the Ras–Raf interface; it is the publication of `7JHP`, not of `4G0N`), which would leak if not filtered (Appendix A-6).
3. **PISA stays pending** (see §3).
4. **A restricted UniProt view**: only the sequence and the feature table are given (§3); the annotation text and the cross-references are not (the cross-references contain the ground-truth PDB ID, see A-5).
5. **Test** (implemented in S5): assert that the ground-truth PDB ID of a benchmark pair and the IDs of all such entries never appear in any tool output.
6. **Partner-interface filter** (added in T6, for `get_partner_interfaces`): this tool asks PDBe which residues of a protein sit in the interface *with each of its partners*, which is exactly the shape of the answer, so it is filtered on two levels. A partner row whose accession is either protein of the pair under study is dropped whole; and a residue is dropped when every PDB entry offered as evidence for it is in the filter set from point 1 — a residue also seen in other complexes is kept, and only the entries that are not held out are reported as its provenance. A partner row with no accession, and a residue with no PDB entry behind it, are both dropped too: the filter's default is to withhold what it cannot check. What was withheld is reported to the agent as **counts only** (`{"partners": 2, "residues": 0}`), never as accessions or PDB IDs, so the agent is told that evidence was held back without being told that a complex of this pair exists. When the filters empty the result the tool returns `pending` and says the filter did it, rather than reporting "no data". Test: `tests/test_t6_partner_interfaces.py` asserts, for every benchmark pair, that a payload deliberately stuffed with the ground-truth entry yields neither that PDB ID nor the partner's accession.
7. **What the relevance-sorted search changed, and what it did not.** `search_pubmed` now
   asks PubMed to sort by relevance instead of taking its default order (the reason is
   measured in [`results/retrieval_diagnosis.md`](../results/retrieval_diagnosis.md)). This
   **increases exposure**: relevance order surfaces the older structural papers, and those
   are exactly the papers that state interface residues — for MDM2–p53 the corpus now
   includes PMID `30679555`, whose residue span is recorded as `[[15, 29]]` in the
   `label_audit` entry for passage `30679555#0` in
   [`results/retrieval_diagnosis.json`](../results/retrieval_diagnosis.json), against a
   ground-truth interface of P04637 17–29. Two things follow, and the second is the limit of the guarantee:
   - The filter itself is unchanged and is applied on this path, including to the extra hits
     fetched to make up the count after filtering. `tests/test_r1_retrieval_fix.py` pins
     that: a held-out PMID is not returned and is not even fetched, at retmax 8 and 25, in
     relevance order.
   - The filter removes the papers **registered at PDBe for the pair's own complex entries**.
     It does not and cannot remove an independent paper that happens to state the same
     interface — the NMR or mutagenesis study that was never deposited as a complex. That
     limit existed before this change; relevance ordering makes it more likely to be reached.
     A benchmark score should be read as "with the pair's own complex and its publications
     hidden", not as "with the answer absent from the literature".
8. **Residual risks (stated honestly)**:
   - An abstract may still describe the binding region in words. The literature filter only blocks "complex-structure papers", not reviews and other literature. This is a kind of evidence the agent may legitimately use, but it makes some cases easier.
   - If another structure of a single protein contains a peptide mimicking the partner, it cannot be recognised automatically.
   - **Paralogues are not filtered, and this matters for the T6 evidence source.** The filter removes complexes of *these two* accessions, not complexes of a close relative. For HRas–RAF1 the RAF1 rows legitimately include complexes with other Ras-family GTPases, which use the same binding face; the agent therefore sees something very close to the answer by a route the filter was never designed to close. This is part of why the score moved when `get_partner_interfaces` was added (see the README's "What the partner-interface source changed" table), and it is a real weakness of this benchmark, not a property of the method: a pair whose partner has no structurally characterised paralogue would gain much less. Closing it would mean filtering by sequence or structural similarity rather than by accession, which is not implemented.
   - The same source can also reveal that a protein is *heavily* studied (dozens of partner complexes) versus barely studied, which correlates with how much the model already knows about it.
   - The UniProt feature table itself comes from historical literature and may reflect the interface indirectly.

## 6. Connection to the existing tools (for S5; this step changes no code)

- `get_md_interface_scores` / `get_tool_prediction` return `pending` for benchmark pairs and never a placeholder number.
- `get_expected_interface_region` is currently hard-coded to FAT10; for benchmark cases it has to read the UniProt feature table instead (S5).
- `map_residues` / `validate_residues` already accept any UniProt accession and can be reused.

## Appendix A: real API calls used in this design (2026-09-26, this machine)

The calls A-1 to A-6 all returned successfully (HTTP 200); A-7 lists endpoints that were probed and failed. Every value was obtained from these calls; no ID was filled in from memory.

- **A-1 UniProt feature table and sequence**: for each of `P24941 P20248 P01112 P04049 Q00987 P04637 Q07817 Q16611 P12004 P38936`, calls to
  `https://rest.uniprot.org/uniprotkb/<ACC>.json` (protein name, length, Domain/Region/Motif features) and
  `https://rest.uniprot.org/uniprotkb/<ACC>.fasta` (residue-name check).
- **A-2 SIFTS mapping**: `https://www.ebi.ac.uk/pdbe/api/mappings/uniprot/<pdb>`, with `<pdb>` = `1fin 4g0n 1ycr 1bxl 1axc`.
  The author numbering of MDM2 chain A in 1YCR is empty in SIFTS, so the author numbering is assumed to equal the UniProt numbering, and this was verified with the residue-name check of A-4 (26/26 agree).
- **A-3 PISA interfaces** (RETIRED, see §2): `https://www.ebi.ac.uk/pdbe/pisa/cgi-bin/interfaces.pisa?<pdb>`, for the same 5 entries. The largest interface connecting the two mapped chains is taken; interface residues = bsa > 0. This endpoint now serves an Angular single-page application for every entry, so these calls can no longer be made.
- **A-3b PDBe graph API interfaces** (current): `https://www.ebi.ac.uk/pdbe/graph-api/uniprot/interface_residues/<accession>`, for each of the 10 accessions. Rows are filtered to the partner accession of the pair, and residues to those whose `interactingPDBEntries` include the ground-truth entry. `indexType` is `UNIPROT`, so no conversion is applied. Responses are cached under `docs/benchmark_evidence/.graph_cache/` because each takes 1-2 minutes.
- **A-4 Residue-name check** (per-residue results and dropped residues are in `bsa_residues_checked`, `dropped_name_mismatch` and `sifts_author_numbers_missing_assumed_equal_unp` of `evidence.json`): the three-letter residue names from A-3 were compared position by position with the UniProt sequences from A-1. Total interface residues per case and number of mismatches:
  1FIN 52+42 all agree; 4G0N 16+17 all agree; 1YCR 26+12 all agree; 1BXL 30+15 with 1 mismatch (chain A position 210, dropped); 1AXC 38+17 all agree.
- **A-5 UniProt leak check**: for the JSON of each of the 10 proteins in A-1, whether features, comments and uniProtKBCrossReferences contain the corresponding ground-truth PDB ID. Result in `evidence.json`: none of the 10 proteins has it in features or comments; all 10 have it in the cross-references (so the cross-references cannot be shown to the agent).
- **A-6 Co-complex entries and literature**:
  - `https://www.ebi.ac.uk/pdbe/search/pdb/select?q=uniprot_accession:<ACC>&fl=pdb_id&rows=20000&wt=json`, once for each of the 10 UniProt accessions; the intersection per protein pair gives the entry counts and IDs of §5.
  - `https://www.ebi.ac.uk/pdbe/api/pdb/entry/summary/<pdb>`, `.../publications/<pdb>`, `.../experiment/<pdb>` (title, method, resolution, publication PMID) for the 5 ground-truth entries; `publications/<pdb>` was also called for all co-complex entries, which gives the PMID counts of §5.
  - `https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=pubmed&retmode=json&retmax=5&term=<query>`, for 5 queries ("CDK2 cyclin A binding interface", "HRAS RAF1 interaction binding domain", "MDM2 p53 interaction binding domain", "BCL2L1 BAK1 interaction binding region", "PCNA CDKN1A p21 interaction binding region"), intersected with the co-complex publication PMIDs: only HRAS–RAF1 hits `34356620`.
  - `https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=pubmed&retmode=json&id=34356620` (title, journal and year are recorded in `leaked_pmid_summaries` of `evidence.json`: Crystal Structure Reveals the Full Ras-Raf Interface and Advances Mechanistic Understanding of Raf Activation, Biomolecules, 2021).
- **A-7 Endpoints that were probed and failed**: `endpoint_probes` in `evidence.json` records the URLs of three probes and their 404 results (`/pdbe/api/pisa/interfaces/1fin`, `/pdbe/api/pdb/entry/interfaces/1fin`, `data.rcsb.org/rest/v1/core/interface/1FIN/1`); none of them was used.

---

# 11. Selection rule for the expansion to 25 cases

**This section was written and committed before any candidate entry was looked at.** The git
history is the evidence: the commit that adds it touches this file only, and no case list,
no `PAIRS` entry and no `benchmark/*.yaml` exists in it. Everything below is mechanical — it
can be executed by a script with no judgement calls, and it was, by
`scripts/select_benchmark_cases.py`.

The point of fixing the rule first is that a benchmark chosen after seeing the scores is not a
benchmark. Any later change to this rule must be its own commit, must state the reason, and
must re-run the **whole** selection from scratch. Changing the rule and keeping the cases that
already scored well is the specific thing this section exists to prevent.

## 11.1 Candidate source

PDBe search API, the same endpoint family as Appendix A-1:

    https://www.ebi.ac.uk/pdbe/search/pdb/select?q=<query>&fl=<fields>&rows=<n>&wt=json

Candidates are PDB entries that have **exactly two distinct UniProt accessions** mapped, both
*Homo sapiens* and both reviewed (Swiss-Prot). Two accessions is what makes the pair
unambiguous: with three or more there is no single "the interface" between "the two proteins",
and the scoring rule in §4 is defined per protein of a pair.

## 11.2 Inclusion criteria — all must hold

| # | Criterion | Threshold | Why this value |
|---|---|---|---|
| a | Distinct UniProt accessions on the entry | exactly 2 | §11.1 |
| b | Both accessions reviewed (Swiss-Prot), *Homo sapiens* | — | the agent's UniProt tools assume a reviewed human entry |
| c | Experimental method | X-ray with resolution ≤ 3.0 Å, **or** Solution NMR | the existing five are four X-ray at 2.3–2.6 Å and one Solution NMR (1BXL), which has no resolution; a rule that excluded NMR would exclude a case already in the set |
| d | UniProt sequence length of each protein | 50 ≤ L ≤ 1000 | existing five span 164–648; the window is wider than the observed range on both sides so it is not fitted to them |
| ~~e~~ | ~~PISA largest interface connecting the two mapped chains, area ≥ 500 Å²~~ | **REMOVED 2026-12-25** | see §11.2.1 |
| f | Interface residues per protein, after the residue-name check | ≥ 10 each | see §11.2.2 — recalibrated against the graph-API truth |

### 11.2.1 Criterion (e) was removed, and what that costs

The PDBe graph API does not report an interface area. Criterion (e) could therefore not be
evaluated at all, which made the rule **unexecutable**: the first entry reaching criterion (e)
would have stopped the selection. It is removed rather than left in place to fail.

**This commit is deliberately placed before any candidate was selected.** At this point no
case has been chosen and no score exists for any candidate, so the revision cannot be fitted
to a result — there is no result to fit it to. Had it been made after the expansion started,
the git history would read "looked, then changed the rule", whatever the reason given. The
order on the branch is: write the rule → change the data source → revise the rule for the new
source → select cases.

**What (e) was for.** An area floor excludes crystal-packing artefacts: small, incidental
contacts between chains that happen to touch in the lattice but are not a biological
interface. A 500 Å² floor is a direct measure of how much surface is actually buried.

**What now does that job, and how much weaker it is.** Criterion (f), the floor on interface
residues per protein, is the surviving filter against the same artefact — a packing contact
typically involves few residues, so a floor on residue count removes much of the same
population. It is **weaker than the area criterion**, and this is stated rather than quietly
dropped:

- A residue count does not say how much surface each residue buries. Twelve residues making
  glancing contact and twelve residues packed into a deep pocket both pass (f); the first
  would have failed (e).
- The count is the number of residues the graph API reports at the interface, which is a
  contact criterion, not a buried-area one. So (f) no longer cross-checks (e) with a different
  kind of measurement — the two remaining interface criteria now come from one source.
- Entries whose only contact between the two chains is a lattice artefact can therefore enter
  the candidate pool if the artefact happens to involve ≥ 10 residues on each side.

No substitute threshold is invented to compensate. Inventing one would mean choosing a number
with no measurement behind it, which is worse than a stated weakness. If an area source
becomes available again — PISA returning, or another endpoint publishing buried surface area —
criterion (e) should be restored, in its own commit, with the whole selection re-run.

### 11.2.2 Criterion (f) was recalibrated for the graph-API truth

The thresholds in this section were originally calibrated against the PISA ground truth. That
truth was rebuilt on 2026-12-25 and lost 26% of its residues (§2), so every threshold derived
from it had to be rechecked against the five cases already in the benchmark — a rule that
excludes a case from its own set is broken.

Measured under the graph-API truth by `python scripts/check_selection_thresholds.py`: the
smallest interface is **MDM2–p53's p53 side (P04637) at 11 residues**, against a floor of 10.
Under the PISA truth the smallest was 12. **The margin is one residue.** The floor is left at
10, because it still admits all five and because 10 is where the stated reason for it bites —
below about ten residues one residue moves recall by more than 10% — but the margin is now
thin enough that it is recorded here rather than left to be rediscovered.

Criteria (e) and (f) are computed by **exactly the code that produced the existing five**:
`docs/benchmark_evidence/pdbe_helpers.py:interface()` (largest interface connecting the two
mapped chains, interface residues = bsa > 0) followed by the SIFTS mapping and the
three-letter residue-name check of Appendix A-2 and A-4. No separate implementation is
written for the new cases, so a new case's ground truth cannot differ in method from an old
one's.

## 11.3 Exclusions

| # | Exclusion | Reason |
|---|---|---|
| g | The unordered accession pair is one of the five already in the benchmark | no duplicates |
| h | An accession already appears in 2 accepted cases | stops one well-studied protein (p53, PCNA) from dominating the set |
| i | A Pfam family already appears in 5 accepted cases (20% of 25) | stops one fold from dominating. Family = the Pfam cross-references on each protein's UniProt entry; a case is counted against every Pfam family either of its proteins carries |

## 11.4 Ordering and how many are taken

Surviving candidates are sorted by **PDB ID ascending, ASCII** — a deterministic key that has
nothing to do with how well any case scores. The sorted list is walked from the top and a
candidate is accepted when it still satisfies (g), (h) and (i) against the cases accepted so
far, until **20** have been accepted, giving 25 with the existing five.

There is no manual pass over the list, and no case is skipped for any reason not in §11.2 or
§11.3. In particular **a case is never dropped because the agent scores badly on it.** If a
case cannot be built at all — the PDBe or PISA call fails, SIFTS has no mapping, the
residue-name check rejects every residue — that is recorded in `results/blocked.md` with the
error, and the walk continues to the next candidate in the same sorted order.

## 11.5 Ground truth and case files

`PAIRS` in `docs/benchmark_evidence/build_evidence.py` is extended with the accepted entries
and the script is re-run, rebuilding `evidence.json` for all 25. `scripts/make_benchmark_cases.py`
then writes `benchmark/<id>.yaml`. Both are the existing scripts, unchanged in method. No
residue, accession or PDB ID is typed by hand at any point.

`literature_query` for a new case is the fixed template `"<NAME_A> <NAME_B> interaction
binding"`, where the names are the UniProt entry-name prefixes. The five existing queries were
written individually and are left as they are; changing them would alter the five cases'
behaviour, which §9 forbids.

## 11.6 Leakage

Every new case goes through the same guard as the existing five (§6): the ground-truth PDB
entry is filtered out of structure results, and literature that states the interface directly
is filtered out. Each new case gets a test proving its own complex and its leaked PMIDs are
blocked. A case whose leakage test fails is not included.
