# Interface dossier — FAT10–MAD2

**Verdict: CONTRADICTED** (about O15205) — none of the 6 predicted residue(s) of O15205 lies inside the expected region Ubiquitin-like 1 (N-terminal domain); the model and the literature/annotation disagree. This dossier reports the disagreement and does not choose between them

Rests on: Domain ranges: UniProt O15205 feature table (verified). Binding region: Theng et al. 2014 PNAS + NMR PDB 2MBE (first FAT10 domain). Use search_literature to corroborate the binding-region claim live.

6 sourced line(s), 4 pending.

| section | finding | source |
|---|---|---|
| Predicted interface (O15205) | 6 residue(s): 163, 162, 164, 160, 165, 161 (MD-contacts(100ns), occupancy >= 0.5) | analysis/md_interface_scores.json |
| Same face with other partners (O15205) | 9 other partner(s); 30 residue(s) lie in the interface against two or more of them | PDB 28MJ, 28MK, 28MQ, 7PYV, 9E8O |
| Same face with other partners (O15205) | the prediction overlaps that reused face at 6 residue(s): 160, 161, 162, 163, 164, 165 | PDB 28MJ, 28MK, 28MQ, 7PYV, 9E8O |
| Literature mutagenesis of those residues (O15205) | no abstracts were retrieved, so whether these residues have been mutated is unknown | **pending — no source** |
| Terminal-proximity trap (O15205) | 6 of 6 interface residues (100%) sit near a chain terminus (6 within 15 of the C-terminus) of a 165-residue sequence. Interfaces built from spatially adjacent chain termini are a reported prediction failure mode: the model can score well while those segments are flexible in vivo and do not bind. Treat the interface as unconfirmed until independent experimental evidence supports it; a contact-occupancy run on the same model inherits that model's geometry and cannot settle the question. This is a caution, not a rejection - a real interface can also lie near a terminus. | computed by agent/structures.py terminal_proximity_check; reported prediction failure mode, not established by this repository; sequence length 165 from UniProt O15205 |
| Predicted interface (Q13257) | nothing to check: no prediction was supplied for this protein | **pending — no source** |
| Same face with other partners (Q13257) | 6 other partner(s); 54 residue(s) lie in the interface against two or more of them | PDB 1GO4, 1KLQ, 2QYF, 2V64, 5KHU, 5LCW, 6F0X, 6TLJ |
| Same face with other partners (Q13257) | there is no predicted interface for this protein to compare against that face | PDB 1GO4, 1KLQ, 2QYF, 2V64, 5KHU, 5LCW, 6F0X, 6TLJ |
| Literature mutagenesis of those residues (Q13257) | no abstracts were retrieved, so whether these residues have been mutated is unknown | **pending — no source** |
| Terminal-proximity trap (Q13257) | not assessed: sequence length is unknown, so distance to the termini cannot be measured | **pending — no source** |

Every line above carries the evidence it rests on. A line marked `pending` is not a finding: it records that the check could not be made. `contradicted` means the sources disagree with the prediction, not that the prediction is wrong. Residue numbering is per UniProt accession and is never compared across proteins.

A residue overlap with another complex is **not** evidence of the same binding mode. A ubiquitin-like modifier, for instance, presents its C-terminal diglycine to every enzyme that conjugates it, so a C-terminal overlap with a conjugation complex is expected and says nothing about non-covalent binding. Read the partner-face lines as 'these residues are at an interface in that entry', and open the entry before drawing anything further from it.
