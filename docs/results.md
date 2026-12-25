# Results

Every number on this page comes from a script in this repository and carries the command
that reproduces it. The first-screen summary lives in the [README](../README.md).

## Key results

<!-- GENERATED:KEYRESULTS:START -->
| Metric | Value | Reproduce |
|---|---|---|
| Benchmark accuracy — agent (with tools, self-directed loop) | 0.77 | `python scripts/run_benchmark.py --runs 3` |
| Benchmark accuracy — no-tool baseline | 0.73 | `python scripts/run_benchmark.py --runs 3` |
| Verdict stability across runs — agent | 0.93 | `python scripts/run_benchmark.py --runs 3` |
| Self-directed loop vs the scripted loop — score | 0.70 vs 0.77, 0.067 LOWER than the scripted loop | `python scripts/run_loop_comparison.py --runs 3` |
| Self-directed loop vs the scripted loop — rounds and cost per run | 6.3 vs 6.2 model calls, $0.0054 vs $0.0055 | `python scripts/run_loop_comparison.py --runs 3` |
| Injected data errors caught | 6 / 7 (86%) | `python scripts/run_error_injection.py` |
| Network failures degraded cleanly (no crash, no invented value) | 6 / 6 (100%) | `python scripts/run_error_injection.py` |
| Time per query (median, agent) | 18.3 s | `python scripts/run_benchmark.py --runs 3` |
| Cost per query (mean, agent) | $0.0060 | `python scripts/run_benchmark.py --runs 3` |
| HTTP cache hit rate during that run | 96.0% (190/198) | `python scripts/run_benchmark.py --runs 3` |
| Literature answers with an *intrinsic* hallucination (contradicts the passage they cite) | 0% of 6 — 3 of them named a residue span, so the span check applied to 3; the other 3 reported no numbers and could not be contradicted | `python scripts/run_rag_eval.py` |
| Literature answers with an *extrinsic* hallucination (unsupported by any retrieved passage) | 17% of 6 — 3 of them named a residue span, so the span check applied to 3; the other 3 reported no numbers and could not be contradicted | `python scripts/run_rag_eval.py` |
| Literature answers whose every citation was verified | 100% of 6 | `python scripts/run_rag_eval.py` |
| Retrieval recall@5 — keyword arm vs dense arm | 0.04 vs 0.25 (on 4 of 6 questions that had a scorable passage) | `python scripts/run_rag_eval.py` |
| Effect of cross-encoder reranking on recall@5 | 0.04 without it, 0.25 with it (+0.21) | `python scripts/run_rag_eval.py` |
| Relevance labels the loose rule produced, and what survives the fixed rule | 21 → 15 over 6 cases (1 removed for having no residue context, 5 for being wider than the interface) | `python scripts/diagnose_retrieval.py` |
| Dense recall@5 under the original measurement's corpus and labels, against the current ones | 0.00 → 0.21 (the full attribution table is in `../results/retrieval_diagnosis.md`) | `python scripts/diagnose_retrieval.py` |
| Best measured retrieval configuration | 0.25 — vector + keyword + rerank (current default); vector only + rerank | `python scripts/diagnose_retrieval.py` |
| Self-consistency sampling, N=5 consensus vs a single sample (tried, no gain — code removed) | 0.900 vs 0.900, at 5.7x the cost ($0.0335 → $0.1927) | see `../results/consistency.md`; the runner was deleted with the feature |
| Per-tool and per-run budgets (enforced in CI) | all within budget since 2026-12-24T16:30:00Z: 3032 recorded tool call(s) across 539 run(s) | `python scripts/check_budgets.py` |
| Cold start: steps from nothing to a demo answering on `/` | 2 steps, 2.1 s for the last one (pypi; uv install and wheel build not timed) | `python scripts/measure_cold_start.py` |
| Benchmark wall clock, sequential vs concurrent | 105.3 s -> 45.8 s (2.3x) | `python scripts/measure_concurrency.py` |

5 protein pairs, 3 run(s) each, model `deepseek-chat`, generated 2026-12-25T07:20:55Z. Full numbers, scoring rule and the training-data caveat for the baseline: [`../results/benchmark.md`](../results/benchmark.md), [`benchmark_design.md`](benchmark_design.md).

**The agent scores +0.033 above the no-tool baseline** (0.767 vs 0.733). Read neither number as interface accuracy on its own: a prediction counts as a hit when it is no longer than 2x the true interface *span*, so for a spread-out interface that limit can exceed the whole protein and a near-whole-chain guess passes. Which hits came from wide guesses, and how this run compares with the previous one, are in [`../results/baseline_snapshot.md`](../results/baseline_snapshot.md); the per-verdict breakdown is in [`../results/failure_analysis.md`](../results/failure_analysis.md).
<!-- GENERATED:KEYRESULTS:END -->

### Does the benchmark measure anything? One free check

<!-- GENERATED:TRUTHROBUSTNESS:START -->
The ground truth was rebuilt from a different source on pdbe-graph-api (was `pisa-xml`) and **68 of 264 truth residues disappeared (26%)** across the 10 protein sides — the largest single loss is b2cl1_bak's Q07817, 29 → 14.

Re-scoring the same submitted predictions against the new truth, with `agent/scoring.py` untouched and no run repeated:

| | old truth (`pisa-xml`) | new truth (`pdbe-graph-api`) |
|---|---|---|
| Benchmark accuracy | 0.7333 | **0.7333** |
| Protein-level hits | 22/30 | 22/30 |
| Protein verdicts that changed | — | **0 of 30** |

Not two changes cancelling: checked one by one, **none of the 30 per-protein 0/0.5/1 verdicts moved**, over 15 recorded runs. So the benchmark is not sensitive to which contact criterion defines a contact — change the definition and the conclusion is the same.

Precision against the old truth is 1.00 on every side, so the new sets are a strict subset: the new source is stricter, not in conflict.

This was free — it came out of replacing a retired data source, not out of an experiment run to produce it. It is evidence about the benchmark's credibility, and it cuts the other way too: a measurement this insensitive to the truth definition is also one that would not notice a better definition.
<!-- GENERATED:TRUTHROBUSTNESS:END -->

Reproduce: `python scripts/compare_ground_truth.py` · the rebuild itself is
`python docs/benchmark_evidence/build_evidence.py`, the truth definitions and the per-side
diff are in [§2 of the benchmark design](benchmark_design.md).

### What the partner-interface source changed, measured

<!-- GENERATED:T6EFFECT:START -->
Three live benchmark runs, model `deepseek-chat`, 5 pairs x 3 runs, same scoring rule (`python scripts/run_benchmark.py --runs 3`; the run files are in [`../results/t6_runs/`](../results/t6_runs/)).

| run | agent | no-tool baseline | agent protein hits | agent runs that errored |
|---|---|---|---|---|
| before `get_partner_interfaces` | 0.467 | 0.700 | 14/30 | 0 |
| with `get_partner_interfaces` | 0.800 | 0.633 | 24/30 | 1 |
| after the malformed-tool-call fix | 0.867 | 0.633 | 26/30 | 0 |

The agent moved **+0.400** (0.467 -> 0.867) and the no-tool baseline **-0.067** (0.700 -> 0.633). Nothing in the baseline's path was changed between these runs, so its movement is the run-to-run variance of the model's own answers at this sample size. Read the agent's change against that, not against zero.

Two changes sit between the first run and the last and both are reported rather than one credited: the new evidence source, and a fix that stops a wrongly-argued tool call from ending a run (`agent/run_agent.py` now hands the error back to the model). Cases that moved: `b2cl1_bak` 0.500 -> 0.667, `cdk2_ccna2` 0.333 -> 1.000, `mdm2_p53` 0.667 -> 1.000, `rash_raf1` 0.167 -> 1.000.
<!-- GENERATED:T6EFFECT:END -->

## Benchmark

<!-- GENERATED:BENCHMARK:START -->
Model `deepseek-chat`, 3 run(s) per case and arm, generated 2026-12-25T07:20:55Z. Score = mean of the two proteins' region hits (recall ≥ 50%, predicted length ≤ 2× the true span).

| pair | truth PDB | agent | no-tool baseline |
|---|---|---|---|
| B2CL1-BAK | 1BXL | 0.50 | 0.50 |
| CDK2-CCNA2 | 1FIN | 0.50 | 1.00 |
| MDM2-P53 | 1YCR | 1.00 | 1.00 |
| PCNA-CDN1A | 1AXC | 0.83 | 0.67 |
| RASH-RAF1 | 4G0N | 1.00 | 0.50 |
| **overall** | | **0.77** | **0.73** |

Error injection (FAT10–MAD2): 6 of 7 injected errors caught (86%); passed through 1; inconclusive 0.

**The agent scores +0.033 above the no-tool baseline** (0.767 vs 0.733). Read neither number as interface accuracy on its own: a prediction counts as a hit when it is no longer than 2x the true interface *span*, so for a spread-out interface that limit can exceed the whole protein and a near-whole-chain guess passes. Which hits came from wide guesses, and how this run compares with the previous one, are in [`../results/baseline_snapshot.md`](../results/baseline_snapshot.md); the per-verdict breakdown is in [`../results/failure_analysis.md`](../results/failure_analysis.md).

Full table (stability, latency, cost): [`../results/benchmark.md`](../results/benchmark.md).
<!-- GENERATED:BENCHMARK:END -->

How to read it: the baseline is the same model answering from memory, so a classic
complex it has seen in training can score well without any tools; the agent-minus-baseline
gap is what the tools add. Few pairs and few runs per pair make a small sample: the numbers
are indicative, not statistically established. Regenerate with
`python scripts/run_benchmark.py` then `python scripts/generate_docs.py`.
