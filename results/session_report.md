# Agent 3.0 (T-series) — session report

One autonomous run on branch `claude/eloquent-meitner-xhb070`. Every figure below is read
from a committed result file; the reproduction command for each is in README's key-results
table. Where something did not help, it says so, and the item was removed.

## Headline

| | before (T0) | after |
|---|---|---|
| Benchmark accuracy, agent | 0.533 | 0.867 |
| Benchmark accuracy, no-tool baseline | 0.300 | 0.633 |
| Test suite | 193 passed, 1 failed | 509 passed, 3 skipped |

Source: `results/baseline_snapshot.md`, which compares the current `results/benchmark.json`
against the earlier run committed at `141fde8`.

**Read the headline with its caveat.** Both arms moved by roughly the same amount, and
nothing in the baseline's path changed between those runs — so much of that movement is the
model and the benchmark being noisy, not the agent getting better. The baseline's own drift
(0.300 to 0.633, and 0.700 to 0.633 within this session alone) is the honest estimate of the
variance floor, and it is wide. The one change with an isolated before/after is T6.

## Per item

**T0 — baseline.** Recorded the starting numbers before touching anything, including a
pre-existing test failure (float drift in a committed cost aggregate), fixed first.

**T1 — terminal-proximity trap check.** `agent/structures.py` reports whether a majority of
interface residues sit within N residues (default 15) of a chain terminus. On FAT10–MAD2 it
returns `caution`: 8 of 15 residues (53%) within 15 of the C-terminus of a 165-residue chain
(`results/terminal_proximity.json`). It never rejects, and it records that its basis is a
reported failure mode rather than something this repository established.

**T2 — ipTM triage.** `agent/cases.py` optionally routes on a model's ipTM (>= 0.8 working
model, 0.6–0.8 caution, < 0.6 unresolved). No ipTM keeps the previous flow. README states
these are community practice, not this project's invention.

**T3 — defensible dossier.** `analysis/build_report.py` emits a dossier where every line
carries a PDB ID, a PMID, a committed file or a named method, and anything without one is
marked `pending`; the verdict is three-way. For FAT10–MAD2 it returns `contradicted`,
unchanged. Blocked twice by the reviewer first: the initial version pooled evidence across
both proteins, so MAD2's interface positions were compared against FAT10's residues.

**T4 — failure classification.** All 30 protein-level verdicts attributed: range shift 2,
span exceeded 2, no evidence 0, parse failure 0, correct 26 (`results/failure_analysis.md`).

**T5 — engineering base.** Async benchmark with bounded concurrency, a sqlite TTL cache over
PDBe/UniProt/PubMed, and retry with tiered timeouts and 429 handling that degrades to
`pending` instead of crashing. Wall clock 105.3 s to 45.8 s (2.3x); the N=3 benchmark ran at
a 94.7% cache hit rate. Network injection: 6 of 6 faults degraded cleanly, 0 crashed, 0
fabricated a value.

**T6 — new evidence source.** `get_partner_interfaces` reports the face a protein uses with
other partners, leakage-guarded and validated. The one item with an isolated measurement:
agent 0.467 to 0.867 (+0.400, 12 more protein-level hits) while the baseline moved -0.067
(`results/t6_effect.json`). Two changes are confounded inside that figure and both are
reported: the new tool, and a fix to malformed tool calls needed to make it work. Paralogues
are deliberately not filtered, which is part of why the score moved; recorded in
`docs/benchmark_design.md` section 5.

**T7 — retrieval pipeline for the literature.** Parse, chunk, embed, hybrid retrieval,
cross-encoder rerank, then generate citing only retrieved passages with every citation
verified — each stage with its own switch and metric. The measurement is largely negative and
is reported as such: the dense arm contributed nothing (recall@5 0.00 against the keyword
arm's 0.75) and the cross-encoder lowered recall@5 from 0.75 to 0.25. Both hallucination
rates were 0% over 6 answers with 100% of citations verified, but none of the 18 generated
answers named a residue span, so the span check had nothing to contradict — the README cell
carries that caveat inside the number. Scope limit, also in README: the ReAct loop's own
`search_literature` tool still returns raw abstracts, so the agent's literature evidence is
not RAG-grounded and the benchmark scores were produced with the unchanged tool.

**T8 — zero install and discoverability.** `uvx` entry points, `server.json` in the MCP
registry schema with both transports, and POSIX demo scripts (both `.bat` files already
existed; only the `.sh` ones were missing). Measuring rather than assuming found a real bug:
the web client's page was absent from the wheel, so a `uvx`-started server answered 200 on
`/health` and 500 on `/`. Cold start: 3 steps, 3.1 s for the final command, with what is not
timed recorded beside it. Nothing was published to PyPI or submitted to the registry — both
are public, one-way actions in the owner's name, and the namespace needs GitHub
authentication this session cannot perform. `docs/zero_install.md` gives the two remaining
commands.

**T9 — budget tests.** Every tool call records its own latency and result size; CI fails when
one exceeds `config/budgets.yaml`. The acceptance criterion is behavioural: lower a budget and
the command CI runs exits 1 naming the tool; restore it and it exits 0. Budgets are calibrated
by arithmetic on the log, not written from intuition — the first draft was, and the checker
rejected four of its numbers against real traffic. Currently 417 recorded tool calls across
214 runs, all within budget.

**T10 — self-consistency sampling: tried, no gain, removed.** Sampling each case 5 times and
scoring the majority consensus interval did not beat a single sample: 0.900 against 0.900 at
5.7x the cost (`results/consistency.md`). Within a single case the sample spread is as wide as
any difference between the arms, so the majority interval mostly discards residues only some
samples found. Per the step's own rule the code was deleted; commit `37293ce` still holds it.
An earlier live attempt scored lower, but its output file was overwritten, so that figure is
not citable and is reported nowhere.

## Removed

| item | what | why |
|---|---|---|
| T10 | the consensus module, its runner and its 16 tests | no improvement at 5.7x the cost; the step directs deletion |
| T7 | nothing removed, but the cross-encoder stage is recommended off for this corpus | it lowered recall@5 from 0.75 to 0.25; the default was left on rather than over-fitting it to the 2 questions that had a scorable passage |

Nothing else was reverted, and `results/blocked.md` was never needed.

## Red lines

All held. `agent/scoring.py`'s `RECALL_MIN = 0.5`, `MAX_SPAN_RATIO = 2.0` and the 0 / 0.5 / 1
verdict are untouched; `agent/leakage.py` and `agent/baseline.py` were extended or left alone,
never weakened; no agent framework (the loop is still hand-written); no chain-of-thought
module; and the FAT10–MAD2 finding is still reported as a contradiction with no winner.
`agent/clinical.py` and `tests/test_clinical.py` did not exist in this checkout, so there was
nothing to delete.

## What a reader should be sceptical about

1. The headline improvement is partly noise — the baseline moved nearly as much with nothing
   changed in its path. Only T6 has an isolated before/after.
2. The span rule is generous on spread-out interfaces: a prediction passes at up to 2x the
   true span, which for a scattered interface can exceed the whole chain.
3. The hallucination rates rest on answers that named no residue span.
4. Retrieval recall rests on 2 scorable questions, and relevance is defined numerically, so
   every recall figure is a lower bound.
5. The agent's own literature tool is not RAG-grounded; only the report and evaluation paths.
6. Nothing is published, so the `uvx`-from-PyPI path has never been run.
