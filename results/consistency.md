# Self-consistency sampling (T10)

`python scripts/run_consistency.py --n 5` at 2026-12-24T13:11:26Z, model `deepseek-chat`. Each case is sampled N times; the majority consensus interval per protein is scored with the same rule as a single answer (`agent/scoring.py`, unchanged: recall ≥ 50%, predicted length ≤ 2× the true span).

| case | N=1 | N=5 consensus | N=1 cost | N=5 cost | sample scores |
|---|---|---|---|---|---|
| b2cl1_bak | 0.500 | 0.500 | $0.0053 | $0.0237 | 0.500, 0.500, 0.500, 0.500, 0.500 |
| cdk2_ccna2 | 1.000 | 1.000 | $0.0101 | $0.0364 | 1.000, 1.000, 0.500, 1.000, 1.000 |
| mdm2_p53 | 1.000 | 1.000 | $0.0045 | $0.0304 | 1.000, 1.000, 1.000, 1.000, 1.000 |
| pcna_cdn1a | 1.000 | 1.000 | $0.0063 | $0.0369 | 1.000, 0.500, 1.000, 0.000, 1.000 |
| rash_raf1 | 1.000 | 1.000 | $0.0074 | $0.0653 | 1.000, 0.500, 1.000, 0.500, 1.000 |
| **overall** | **0.900** | **0.900** | **$0.0335** | **$0.1927** | |

**Verdict: no change.** N=5 scores exactly the same as a single sample, for 5.7x the cost. Sampling bought nothing measurable here.

---

*Note added by hand after this file was generated (the only hand-written lines in it): the
generator, `scripts/run_consistency.py`, together with `agent/consistency.py` and its tests,
was **deleted** in commit `e724648` because the step directs deletion when sampling does not
improve the score — which is what the table above shows. Commit `37293ce` still holds all
three if you want to re-run this. An earlier live attempt scored lower than the table above,
but its output file was overwritten by this run, so that figure is not citable and is not
reported as a result anywhere.*
