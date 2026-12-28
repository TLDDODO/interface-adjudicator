# Honest status — real vs cited vs pending

| Component | Status |
| --- | --- |
| ReAct agent loop (LLM plans, calls tools, reasons, in a loop) | ✅ real |
| 100 ns MD contact occupancy (per-residue MAD2 contact fraction) | ✅ real evidence (own Amber run, done on an HPC node in June 2026); the trajectory and raw outputs can no longer be accessed — only the committed scores, the analysis scripts and the raw session record remain (see *MD provenance* below) |
| `validate_residues` vs the real UniProt O15205 sequence | ✅ real · ✅ the MD residue labels were checked against the live UniProt sequence on 2026-09-26 (`live` test passed) |
| PDBe retrieval — `fetch_structures` queries the PDBe MCP search server live (`uvx pdbe-mcp-server`) and falls back to a verified FAT10 snapshot (6GF1, 6GF2, 2MBE, 7PYV) when `uvx` or the network is unavailable | ✅ snapshot entries are genuine FAT10 structures (none are FAT10:MAD2 complexes — none exist) · ✅ the live path is wired, unit-tested, and its `live` test passed against PDBe on 2026-09-26 (local machine; see [`progress.md`](progress.md)) |
| FAT10 domain boundaries (UBL1 6–81, UBL2 90–163) | ✅ verified from the UniProt feature table |
| Expected binding region (MAD2 → UBL1) | 📚 cited (Theng et al. 2014 PNAS; NMR PDB 2MBE) — not derived here |
| Multi-agent debate + calibrated judge | ✅ real mechanism |
| Weak-vs-strong model comparison | ✅ real mechanism |
| Benchmark over protein pairs with experimental complexes (agent vs no-tool baseline) | ✅ real live run; scores in the generated results table (small sample, indicative only) |
| Error injection on FAT10–MAD2 | ✅ real live run against UniProt; it also reports what is *not* detected (fabricated score values on real residue labels) |
| Dify integration ([`dify_setup.md`](dify_setup.md)) | ⏳ documented and the API schema is tested, but not walked through on a real Dify install |
| AFM / HADDOCK / PISA per-residue scores | ⏳ pending — no team data yet; reported as `pending`, never faked |
| Which side (MD vs literature) is correct | ❌ unknown — no experimental complex; the pipeline recommends a test |

## Data provenance and limitations

- The MD interface reflects the AF3 *starting pose*, so it is a **consistency check on
  that model, not independent validation** of the binding site.
- Analysis is a **single MD replica (n = 1)**.

### MD provenance

- The MD was completed in June 2026 on an HPC node. The trajectory and the raw output files are
  **no longer accessible** and cannot be re-analysed.
- The repository keeps what survives: the analysis scripts (`analysis/`, including
  `interface_occupancy.cpptraj`), the **original HPC session record**
  (`analysis/md_raw/hpc_session_log.txt`, kept unmodified) and the result file
  (`analysis/md_interface_scores.json`). `md_interface_scores.json` cannot be re-derived from a
  trajectory here.
- The identity of the simulated system was **verified by a partial sequence alignment**: the record's
  topology residues 1–59 match UniProt O15205 (FAT10) 1–59 and residues 291–370 match Q13257 (MAD2)
  126–205 (`live` test `tests/test_md_raw_record.py`, run on 2026-09-26; details in [`progress.md`](progress.md)).
  The other residues of the topology are not shown in the record and are not checked.
- The file name `interface_occupancy.cpptraj` was inherited from a template; the system is FAT10–MAD2.
- The "AlphaFold docked the flexible C-terminal tail" explanation is a **hypothesis**,
  not proven; confirming it needs AF3's own ipTM/PAE at that interface.

#### Two limits of the occupancy numbers that can no longer be resolved

The MD cannot be re-run (the GPU node is gone), so these are permanent properties of the
committed scores rather than open to-dos. Both are read off the committed files themselves.

1. **`nativecontacts` fixes the contact set from the reference/first frame.** The run used
   cpptraj's `nativecontacts` (see `analysis/interface_occupancy.cpptraj`), which decides what
   counts as a contact from the reference frame and then tracks those. A contact that only
   forms later in the 100 ns is therefore undercounted or missed. `analysis/md_to_scores.py`
   has said so since it was written - "this is a first real pass" - but the limitation never
   reached this page, so it is recorded here.

2. **The committed score is a per-residue MAXIMUM over atom pairs, not the residue's own
   occupancy.** The two files disagree on the definition, and the disagreement is worth
   writing down because it can no longer be settled by re-deriving anything:
   - `interface_occupancy.cpptraj` describes occupancy in prose as "the fraction of frames in
     which a FAT10 residue has at least one heavy-atom contact (<= 4.5 A) with any MAD2 heavy
     atom", and writes that quantity with `resout` to `fat10_mad2_byres.dat`.
   - `md_to_scores.py` reads a different output - `fat10_mad2_pairs.dat`, from
     `writecontacts` - and takes, per FAT10 residue, the MAX fraction-of-frames over that
     residue's atom-atom contacts.

   A single atom pair's best fraction is at most the fraction of frames in which any of the
   residue's pairs is in contact, so the committed numbers are a **lower bound** on the
   residue occupancy the prose describes. This does not affect the finding that every
   persistent contact lies outside UBL1 6-81 - a lower bound that is high is still high - but
   any absolute reading of a score should carry it.

Neither limit is a reason to discard the MD evidence, and neither changes the conclusion the
project reports. They are written here because this project's own standard is to say how hard
each piece of evidence is, and the MD - the one piece that cannot be regenerated - was the
piece whose limits were least visible.
