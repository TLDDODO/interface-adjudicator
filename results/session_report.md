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
6. It is now published (see Release below), but the `uvx`-from-PyPI path still has not
   been run end to end from a clean machine by anyone here. Publication is not that proof.

---

# Release — 2.0.2 on PyPI and the MCP registry (2026-12-25)

Both are live:

| Where | What |
|---|---|
| PyPI | `interface-adjudicator` **2.0.2**, wheel + sdist, latest · https://pypi.org/project/interface-adjudicator/ |
| MCP registry | `io.github.TLDDODO/interface-adjudicator` **2.0.2**, status `active`, `isLatest: true` |

Both transports are registered: the registry returns
`transports: ['stdio', 'streamable-http']`.

Published by `.github/workflows/publish.yml` on tag `v2.0.2` (commit `a93e84e`), run #3,
with `check` → `pypi` → `mcp-registry` all green. Trusted Publishing throughout: no API
token exists anywhere in the repository or in GitHub secrets, for either registry.

## Why streamable-http moved out of `remotes`

Publishing `v2.0.1` failed, and the reason was a field chosen wrongly when `server.json`
was first written — not a problem with M1's requirement:

    remotes[0].url (semantic): invalid remote URL: http://127.0.0.1:8765/mcp
    Reference: invalid-remote-url

In the registry's schema, `packages[].transport` is a **`LocalTransport`** — described as
"Transport protocol configuration for local/package context", and its `anyOf` includes
`streamable-http`. `remotes[]` is a **`RemoteTransport`**: an endpoint other people can
reach. This server is started locally and listens on loopback, so `127.0.0.1` is meaningless
as a remote and the registry is right to refuse it. It belongs on the package.

The entry became a second `packages` entry for the same PyPI package, and `remotes` was
removed. Both transports are still declared, so nothing M1 asked for was given up.

This was checked **before** the real file was edited. The registry exposes
`POST /v0.1/validate` ("Validate a server.json file without publishing it"), so no
third-party binary had to be downloaded and run locally. Sending the then-current file to
that endpoint reproduced CI's error verbatim — which is what proves it is the same validator
— and the candidate returned `valid: true`. Also learned there: `validate` does **not**
check that the version exists on PyPI, so the workflow's wait-for-visibility loop is still
needed before `publish`.

## The false contradiction: PyPI's JSON API lags

Right after run #3 went green, the registry showed 2.0.2 while
`https://pypi.org/pypi/interface-adjudicator/json` still listed only 2.0.1 — with the
`pypi` job reporting success. That looked like a green job that had uploaded nothing.

It had uploaded. The job log holds the upload lines for both artefacts and prints the 2.0.2
project URL; the version-specific endpoint `/pypi/interface-adjudicator/2.0.2/json` returned
2.0.2; and a re-read of the project JSON then listed `['2.0.1', '2.0.2']`. **The first read
was a cached response.**

The lesson is not about PyPI. A single read of a cached, eventually-consistent API is not
evidence of absence. Confirm against a second, narrower source — here the version-specific
endpoint and the upload log — before concluding that a step did not do its work. The same
lag is why `publish.yml` waits for the package to become visible: the registry fetches it to
check the `mcp-name` string, and a stale index surfaces as "Package validation failed",
which reads like a real rejection.

## Earlier attempts, kept rather than tidied away

- `v2.0.0` (run #1) stopped at `check`; `pypi` and `mcp-registry` were skipped. **Nothing was
  published.** The tag still points at `4b0c84f`, the commit whose bugs the later work fixed.
- `v2.0.1` (run #2) published to PyPI and then failed registry validation as above. **2.0.1
  is still on PyPI and cannot be withdrawn by re-uploading** — which is why the fix went out
  as 2.0.2 rather than reusing the number. `skip-existing` was deliberately not added: it
  would make a green `pypi` job stop meaning the upload happened.

## Still open

- The `release` environment has **no required reviewer**, so neither publishing job pauses
  for approval. Evidence: each job started 6–7 seconds after being created, and the
  environment does exist (PyPI's Trusted Publisher names it, and the OIDC token was
  accepted). The `environments` API is blocked from the session that checked, so this is
  inference from two independent facts rather than a direct read. It is set in
  Settings → Environments → release.
- PyPI reports `provenance: false` for both 2.0.2 files although the job generated and
  uploaded attestations (the log carries both DSSE statements with the files' SHA-256
  digests). This may be the same indexing lag; it was not chased down.
