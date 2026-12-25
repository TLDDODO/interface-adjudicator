# The two cases with no relevant passage — diagnosis, no code changed

Asked to decide between two causes before touching anything: the query is wrong (the articles
come back but do not discuss the interface), or PubMed has nothing on the pair. **Neither is
the answer for `fat10_mad2`, and for `b2cl1_bak` the answer has a part that cannot be fixed
without crossing a red line.** Both are below with the measurements.

## 1. What is actually sent, and what comes back

| case | query as committed | withheld by the leak filter | returned | stating a residue range |
|---|---|---|---|---|
| `fat10_mad2` | `FAT10 MAD2 interaction ubiquitin-like domain` | 0 | 1 | **0** |
| `b2cl1_bak` | `BCL2L1 BAK1 interaction binding region` | 3 | 5 | **0** |

`fat10_mad2`'s single article is topically correct — *Disruption of FAT10-MAD2 binding
inhibits tumor progression* (PMID 25422469) — and states no residue range.
`b2cl1_bak`'s five are peripheral: p53 with BAK, phage-display selection of Bcl-xL binders,
terphenyl proteomimetics, the BH4 domain.

## 2. It is not the query

Seven variants per case, from narrower to much broader, each allowed up to 25 articles:

| case | query | returned | with a range |
|---|---|---|---|
| `fat10_mad2` | `FAT10 MAD2` | 9 | 0 |
| `fat10_mad2` | `FAT10 MAD2 binding interface residues` | 1 | 0 |
| `fat10_mad2` | `FAT10 ubiquitin-like protein binding interface residues mutagenesis` | 0 | 0 |
| `fat10_mad2` | `FAT10` | 25 | 0 |
| `fat10_mad2` | `FAT10 ubiquitin-like modifier` | 25 | 0 |
| `b2cl1_bak` | `Bcl-xL BAK BH3 binding interface residues` | 2 | 0 |
| `b2cl1_bak` | `Bcl-xL Bak crystal structure binding interface residues mutagenesis` | 0 | 0 |
| `b2cl1_bak` | `Bcl-xL Bak` | 25 | 0 |
| `b2cl1_bak` | `BCL2L1 BAK1` | 25 | 0 |
| `b2cl1_bak` | `Bcl-xL BH3 peptide complex` | 25 | 0 |
| `b2cl1_bak` | `Bak BH3 Bcl-xL residues` | 25 | 0 |

**Adding structural terms makes it worse, not better.** PubMed ANDs the terms, so
`crystal structure`, `interface`, `residues` and `mutagenesis` narrow the pool to nothing —
two of the variants return zero articles. The broad queries return a full 25 and still not one
abstract states a residue range. Rewriting the query is not the fix, and the obvious rewrite
is actively harmful.

## 3. For `fat10_mad2` it is the corpus, not the search — and this is already built

The information exists; it is in the body of the papers, not the abstracts. Measured on the
committed full-text corpus, and independently consistent with what the R6 round recorded in
[`retrieval_v2.md`](retrieval_v2.md) §3:

| case | chunks (abstracts) | chunks (full text) | stating a range | labelled relevant (abs → full) |
|---|---|---|---|---|
| `fat10_mad2` | 3 | 210 | 16 | **0 → 12** |
| `b2cl1_bak` | 15 | 45 | 1 | **0 → 0** |

So the third cause, the one neither hypothesis covered: **abstract-only retrieval**. For
`fat10_mad2` the full-text path (built in R6, `scripts/compare_embedders.py --corpus fulltext`)
turns 0 relevant passages into 12. It is not the default because the corpus takes about an hour
to build cold and its 7.5 MB of text is not committed.

## 4. For `b2cl1_bak` the evidence that exists is what the leak filter withholds

Checked in code rather than reasoned about, as instructed. `agent/leakage.py`'s module
docstring states the rule verbatim:

> For a benchmark pair the agent must not see ANY experimental complex of the two proteins,
> **nor the papers that report them** … literature: PMIDs published for those entries are
> removed

So the proposed second route — take the PDB entry's primary citation, since that paper
describes the structure by definition — **is exactly what the committed rule forbids**, and
not by interpretation. For this case the withheld set is:

| PMID | entry it reports |
|---|---|
| 9020082 | **1BXL** — the ground-truth entry for this case |
| 22515821 | 2LP8 |
| 27198225 | 5FMK |

Using PMID 9020082 would hand the agent the paper describing the very structure the ground
truth is computed from. That the numbers come from a PDBe contact calculation rather than from
the paper does not make it safe: the paper states the interface in prose, which is the leakage
the rule exists to prevent (`docs/benchmark_design.md` §5, and CLAUDE.md's iron rule "out of
literature if it states the interface directly"). **Route 2 is not taken.**

What is left for `b2cl1_bak` after the filter is genuinely thin: 46 full-text chunks with one
residue range in total, because open-access coverage for this pair is poor — against over 1400
chunks each for `cdk2_ccna2`, `mdm2_p53` and `rash_raf1`. Abstracts: nothing, across six
queries. This case is **unanswerable from literature without weakening the leak filter**, which
is a red line, so it stays unanswerable and is reported as such.

## 5. A correction to the premise this round started from

The reasoning for going upstream was that a third of the benchmark is being asked to answer
without ever receiving the paper. Checked against which cases the benchmark actually scores:

- **`fat10_mad2` is not in the benchmark.** It lives in `cases/fat10_mad2.yaml` with
  `benchmark: false`; the scored set is the five files in `benchmark/`. Fixing it changes the
  case study, not the benchmark score or the gap.
- **`b2cl1_bak` is in the benchmark**, and is the one blocked by the leak filter.

So of the two empty corpora, one cannot move the benchmark number and the other cannot be
fixed without crossing a red line. **Repairing the upstream will not widen the agent-vs-baseline
gap on the current five cases.** It is still worth doing for the case study and for any future
pair with open-access full text — but not for the reason the round was opened.

Reproduce: `python scripts/diagnose_empty_corpora.py`
