# Interface Adjudicator

[![tests](https://github.com/TLDDODO/sv-agent-poc/actions/workflows/tests.yml/badge.svg)](https://github.com/TLDDODO/sv-agent-poc/actions/workflows/tests.yml)

**Tells you where two proteins bind, from real evidence — and says so plainly when the
evidence does not agree.** A hand-written ReAct loop over PDBe, UniProt, PubMed and MD
contact data; no agent framework. Case study: FAT10–MAD2.

<!-- mcp-name: io.github.TLDDODO/interface-adjudicator -->

## Install and run it in one command

```bash
uvx --from interface-adjudicator interface-adjudicator-web   # web client on :8000
uvx interface-adjudicator                                     # MCP server on stdio
```

## Results

<!-- GENERATED:HEADLINE:START -->
| | | what it is | reproduce |
|---|---|---|---|
| **Literature retrieval recall** | **0.250 → 0.917** | `top_k` 5 → 20 plus a residue-range signal in the reranker; offline, no LLM | `python scripts/measure_retrieval_depth.py --sweep` |
| **Cost and latency per query** | **-17% cost, -10% latency** | $0.00722 → $0.00600 and 20.3s → 18.3s: better evidence arrives earlier, so the loop runs fewer turns | `python scripts/compare_benchmark_runs.py` |
| **Benchmark, protein-level verdicts** | **23/30** | score 0.767 against a no-tool baseline's 0.733; 5 pairs × 3 runs. The baseline moved more than the agent did between these two runs, so read the gap with that in mind | `python scripts/run_benchmark.py --runs 3` |
<!-- GENERATED:HEADLINE:END -->

Every number in this file comes from a script in this repo and carries the command that
reproduces it. Where something did not improve, it says so: the self-directed loop scored
*lower* than the scripted one, self-consistency sampling bought nothing at 5.7× the cost, and
enlarging the candidate pool on its own changed nothing. The full table is under
[Key results](#key-results); the scoring rule and the baseline's training-data caveat are in
[`docs/benchmark_design.md`](docs/benchmark_design.md).

## Install from source

Not yet uploaded to PyPI — that is a one-way public action needing the owner's credentials,
and the two remaining commands are written out in [`docs/zero_install.md`](docs/zero_install.md)
rather than run. Everything up to the upload is verified from a locally built wheel in a clean
virtualenv: `pip install` 8 s, `GET /health` 200 after 1 s, `GET /` 200 serving the real
22,456-byte page, and `uvx --from ./dist/*.whl interface-adjudicator-web` answering on the
homepage **3 s** after one command. Reproduce with
`python -m build --wheel && python scripts/measure_cold_start.py`.

```bash
git clone https://github.com/TLDDODO/sv-agent-poc && cd sv-agent-poc   # from source
pip install -r requirements.txt && ./scripts/start_demo.sh             # .bat on Windows
```

## What it is

The Interface Adjudicator is an autonomous LLM agent for structural- and computational-biology
teams who need a fast, evidence-grounded first read on where two proteins bind, before
committing to an experiment. It never invents a residue, score or citation: every claim is
labelled **live** (fetched during that run), **cited** (a published result, not re-derived) or
**pending** (no data — never a placeholder number), and when its own evidence disagrees with the
literature it reports the contradiction and refuses to pick a winner. It is not just a demo —
it ships with a benchmark against a no-tool baseline, an error-injection test suite, and a
workload/cost report generated straight from logged runs (see "Key results" below), and it is
reachable from a plain web page, an MCP client such as Claude Desktop, or Dify.

## How it is built, and where to look

**A hand-written ReAct loop — no LangChain, no LangGraph, no agent framework of any kind.**
That is a deliberate choice, not an omission: the loop is ~200 lines in
[`agent/run_agent.py`](agent/run_agent.py), so every tool call, retry and guard is readable
and testable, and nothing decides anything on your behalf behind an abstraction. The tools
and their JSON schema are in [`agent/tools.py`](agent/tools.py).

The loop decides its own next move. After every tool returns, the current evidence state —
what has been collected, each item labelled live / cited / pending, and which protein still
has nothing supporting it — goes back to the model, which chooses the next tool, the debate,
or to stop; the run log records that choice and the reason for it. It stops when the agent
submits, or at the per-run ceiling in [`config/budgets.yaml`](config/budgets.yaml), not after
a fixed number of rounds. `AGENT_ADAPTIVE=0` switches back to the scripted flow.
**On the benchmark this did not improve the score** — the measurement is in
[`results/adaptive_loop.md`](results/adaptive_loop.md) and in the table below, reported as it
came out.

The four mechanisms worth reading first, each with its file:

| mechanism | where | what it does |
|---|---|---|
| **Trajectory logging** | [`agent/runlog.py`](agent/runlog.py) → [`results/runs.jsonl`](results/runs.jsonl) | one JSON line per run: model, tokens, cost, wall clock, the ordered tool list, and since T9 each call's own latency and result size. `agent/run_agent.py` also returns the full transcript (every tool call and result), which the web client and `analysis/` render. |
| **Error injection** | [`agent/error_injection.py`](agent/error_injection.py) → [`scripts/run_error_injection.py`](scripts/run_error_injection.py) | deliberately corrupt inputs (shifted residue numbering, residues past the sequence end, fabricated MD scores, a wrong accession) and network faults (timeout, reset, 429, truncated JSON), counting what is caught versus what passes through — a miss is counted, never hidden. |
| **Leakage prevention** | [`agent/leakage.py`](agent/leakage.py) | keeps a benchmark pair's own experimental complex out of everything the agent can see — PDBe entries, PubMed PMIDs, and a final `guard()` over tool output. [`docs/benchmark_design.md`](docs/benchmark_design.md) §5 has the method and the residual risks. |
| **Abstention** | [`agent/tools.py`](agent/tools.py) (`_pending`), [`agent/cases.py`](agent/cases.py) (ipTM bands), [`analysis/build_report.py`](analysis/build_report.py) (`insufficient`) | no data returns `pending` with a reason, never a placeholder number; a low-ipTM model is routed to `unresolved` instead of being analysed; and a dossier line with no PDB ID or PMID is marked `pending` rather than asserted. The FAT10–MAD2 verdict itself abstains: the MD-versus-literature conflict is reported as a contradiction with no winner. |

## Screenshots

<img src="docs/img/web_client.png" alt="The web client after a completed FAT10-MAD2 run: the step-by-step timeline, the conclusion with points to watch, and the evidence table with live/cited/pending labels." width="640">

*The web client (`docker compose up -d`, then `http://127.0.0.1:8000/`) after a real FAT10–MAD2
run: the completed step-by-step timeline, the conclusion, and the evidence table.*

<img src="integrations/dify/dify_q2.png" alt="The same agent answering through Dify: a full investigation of FAT10-MAD2, reporting the MD-vs-literature contradiction without picking a side." width="640">

*The same agent answering through [Dify](docs/dify_setup.md) — a chat interface for people who
don't want to use the web page or an MCP client directly.*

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
| Dense recall@5 under the original measurement's corpus and labels, against the current ones | 0.00 → 0.21 (the full attribution table is in `results/retrieval_diagnosis.md`) | `python scripts/diagnose_retrieval.py` |
| Best measured retrieval configuration | 0.25 — vector + keyword + rerank (current default); vector only + rerank | `python scripts/diagnose_retrieval.py` |
| Self-consistency sampling, N=5 consensus vs a single sample (tried, no gain — code removed) | 0.900 vs 0.900, at 5.7x the cost ($0.0335 → $0.1927) | see `results/consistency.md`; the runner was deleted with the feature |
| Per-tool and per-run budgets (enforced in CI) | all within budget since 2026-12-24T16:30:00Z: 3032 recorded tool call(s) across 539 run(s) | `python scripts/check_budgets.py` |
| Cold start: steps from nothing to a demo answering on `/` | 3 steps, 3.1 s for the last one (local wheel (package not published); uv install and wheel build not timed) | `python scripts/measure_cold_start.py` |
| Benchmark wall clock, sequential vs concurrent | 105.3 s -> 45.8 s (2.3x) | `python scripts/measure_concurrency.py` |

5 protein pairs, 3 run(s) each, model `deepseek-chat`, generated 2026-12-25T07:20:55Z. Full numbers, scoring rule and the training-data caveat for the baseline: [`results/benchmark.md`](results/benchmark.md), [`docs/benchmark_design.md`](docs/benchmark_design.md).

**The agent scores +0.033 above the no-tool baseline** (0.767 vs 0.733). Read neither number as interface accuracy on its own: a prediction counts as a hit when it is no longer than 2x the true interface *span*, so for a spread-out interface that limit can exceed the whole protein and a near-whole-chain guess passes. Which hits came from wide guesses, and how this run compares with the previous one, are in [`results/baseline_snapshot.md`](results/baseline_snapshot.md); the per-verdict breakdown is in [`results/failure_analysis.md`](results/failure_analysis.md).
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
diff are in [§2 of the benchmark design](docs/benchmark_design.md).

## Quick start

```powershell
git clone https://github.com/TLDDODO/sv-agent-poc.git
cd sv-agent-poc
copy .env.example .env   # optional: add DEEPSEEK_API_KEY
scripts\start_demo.bat   # or: docker compose up -d --build
```

On Linux or macOS:

```bash
git clone https://github.com/TLDDODO/sv-agent-poc.git && cd sv-agent-poc
cp .env.example .env     # optional: add DEEPSEEK_API_KEY
./scripts/start_demo.sh  # add --no-dify to start only this repo's containers
```

Without Docker at all, and without a virtualenv — build the wheel once, then
`uvx --from ./dist/*.whl interface-adjudicator-web`. See
[`docs/zero_install.md`](docs/zero_install.md), which also says plainly what is **not** done:
the package is not published to PyPI and `server.json` is not submitted to the MCP registry,
because both are public, one-way actions that need your credentials.

- Web client: **http://127.0.0.1:8000/** — pick a preset or type a protein pair, press Run.
- Dify (if deployed separately, see `docs/dify_setup.md`): **http://localhost**

No terminal window needs to stay open; both containers `restart: unless-stopped`. Details for
every other way to run this (local Python, CLI, Claude Desktop via MCP) are further down.

![FAT10–MAD2 interface: the persistent MD contacts (red) sit on FAT10's C-terminal region — outside the NMR-expected UBL1 binding site (blue). MAD2 in grey.](interface_labeled.png)

An LLM agent that adjudicates where **MAD2** binds **FAT10**, grounding every fact in
a tool call — PDBe structures, the real UniProt sequence, a 100 ns molecular-dynamics
run, and PubMed — and, when the evidence conflicts with the literature, convening a
**multi-agent debate** to reach a *calibrated* verdict instead of a false one.

The agent does not predict interfaces or invent numbers. It retrieves, validates,
compares the real MD contact map against the literature-expected binding region, and
— crucially — when the model and the literature disagree it reports the **contradiction
as a fact without declaring a winner**, because no experimental FAT10–MAD2 complex
exists to serve as ground truth.

## The finding this pipeline surfaces

The 100 ns MD (run on an AlphaFold3 starting model) puts the persistent FAT10–MAD2
interface on FAT10's **C-terminal region** (I163, C162, G164, C160, G165, Y161 …),
while the literature/NMR expects MAD2 to bind FAT10's **N-terminal UBL1 domain
(residues 6–81)**. Every persistent contact falls *outside* the expected region, so
the deterministic check **flags the model** and the debate recommends an experiment —
it does not pronounce the MD "right" or the literature "wrong."

## Architecture

```
goal ─▶ [ReAct agent: DeepSeek plans + calls tools in a loop]
             │
             ├─ search_literature            → PubMed abstracts (live) / cited fallback
             ├─ get_expected_interface_region→ UBL1 6–81 (UniProt + Theng 2014, CITED)
             ├─ fetch_structures             → PDBe live MCP query → fallback: verified FAT10 snapshot
             ├─ validate_residues            → real UniProt sequence (catches bad numbering)
             ├─ get_md_interface_scores      → real 100 ns MD contact occupancy
             └─ convene_debate  ─▶ [MD advocate] vs [NMR advocate] ─▶ [Judge → calibrated verdict]
             │
        submit_adjudication  →  report + full reasoning/tool trace
```

Design principles: **no fabricated data** (unavailable tools report `pending`, never
placeholder numbers); **no false ground truth** (contradictions are reported, winners
are not declared); every residue and score originates from a tool, never the model.

### Reliability checks on a predicted interface

Two checks ask whether a predicted interface deserves to be believed. Both only route or
annotate — neither overrules a prediction, and neither is a verdict about the biology.

| Check | What it asks | Where |
| --- | --- | --- |
| **Terminal-proximity trap** | Do most interface residues sit within N residues (default 15, `$TERMINAL_WINDOW`) of a chain N/C terminus? If so it reports `caution` and the reason. Interfaces built from spatially adjacent chain termini are a reported failure mode: a model can score well while those segments are flexible in vivo and do not bind. | `agent/structures.py` → `terminal_proximity_check`; recorded in `results/terminal_proximity.json` |
| **ipTM triage** | Given an AlphaFold model's ipTM: `≥ 0.8` → working model, `0.6–0.8` → caution (run the full cross-check), `< 0.6` → unresolved. A case with no ipTM runs the existing flow unchanged. | `agent/cases.py` → `iptm_triage`, `Case.iptm` |

**Where these numbers come from:** the ipTM cut-offs are the convention the
structure-prediction community uses, and the terminal window is a convention too. Neither
is this project's invention, and nothing in this repository measures or validates them —
they are routing thresholds, not findings. The terminal-proximity *result* for FAT10–MAD2
is produced by `scripts/run_terminal_check.py`, not typed in.

## v1 → v2: what was added and why

v1 was evaluated on one case (n = 1). v2 keeps every v1 capability and adds what a
trustworthy agent project needs: tests, run logs, an evaluation, and a way for
non-programmers to use it.

| Added | Why |
| --- | --- |
| **Tests + CI** (`tests/`, `.github/workflows/tests.yml`; `pytest -q` runs offline with no key, `--run-live` for network tests) | v1 had none; a regression test pins the FAT10–MAD2 behaviour |
| **Run logging** (`results/runs.jsonl`: tokens, latency, tool order, cost from `config/pricing.yaml`) | to know what a run costs and how long it takes |
| **Benchmark** (`benchmark/`, `scripts/run_benchmark.py`; design in `docs/benchmark_design.md`) | replaces "works on one case" with a score over several protein pairs that have experimental complexes |
| **Answer-leak prevention** (`agent/leakage.py`) | the agent must not see any experimental complex of the pair it is asked about, nor its papers |
| **No-tool baseline** (same model, no tools) | measures what the tools add over the model reciting a classic complex it may have seen in training |
| **Error injection** (`agent/error_injection.py`, FAT10–MAD2) | measures whether wrong input (shifted numbering, out-of-range residues, fabricated MD scores, wrong UniProt accession) is caught, and reports what is not |
| **Generalised inputs** (`agent/cases.py`, `cases/`) | tools take the protein pair from a case instead of FAT10/MAD2 constants |
| **Terminal-proximity trap check** (`agent/structures.py`) | flags an interface that is mostly packed against a chain terminus — a reported prediction failure mode — as `caution`, with the reason |
| **ipTM triage** (`agent/cases.py`) | routes a pair by its AlphaFold ipTM into working-model / caution / unresolved, using the community's cut-offs |
| **Partner-interface evidence** (`agent/partners.py`, `get_partner_interfaces` in `agent/tools.py`) | the face each protein uses in solved complexes with *other* partners, from PDBe, with the pair's own complexes withheld — proteins reuse binding surfaces, so this is a real pointer to where an unsolved interface sits |
| **Defensible dossier** (`analysis/build_report.py`; `python scripts/run_dossier.py` → the committed [`results/t3_dossier.md`](results/t3_dossier.md), or `python -m analysis.build_report` → `outputs/dossier.md`) | one page a structural biologist can argue with: the predicted interface, whether the protein reuses that face with other partners, whether the literature mentions those residues, whether the terminal-proximity trap applies, and a `supported / contradicted / insufficient` verdict. Every line carries a PDB ID, a PMID or a repository file; a line with no source is marked `pending` and is not a finding |
| **Bounded-concurrency benchmark + on-disk cache + retrying fetch** (`agent/benchmark.py`, `agent/httpcache.py`, `agent/net.py`) | the benchmark ran serially and re-fetched everything each time; an upstream hiccup crashed a run instead of degrading |
| **Self-consistency sampling — tried, no gain, removed** | sampling each case 5 times and scoring the majority consensus interval did **not** beat a single sample, at several times the cost — the figures are in the key-results table above and in [`results/consistency.md`](results/consistency.md). The consensus module, its runner and its 16 tests were deleted — commit `37293ce` still holds them if you want to read or re-run them. |
| **Per-tool and per-run budgets** (`config/budgets.yaml`, `agent/budgets.py`, `scripts/check_budgets.py`) | every tool call records its wall clock and its result size in `results/runs.jsonl`; CI fails when one goes over its budget. Budgets are calibrated by arithmetic on the log (`check_budgets.py --suggest`), not written from intuition — the first draft was, and the checker rejected four of its numbers against real traffic before they were raised to fit the evidence. Latency is exact; the token figure is a character count converted by a stated rule, and is labelled an approximation everywhere it appears |
| **Zero-install start and discoverability** (`pyproject.toml`, `server.json`, `scripts/start_demo.sh`, `docs/zero_install.md`) | **Not published to PyPI or the MCP registry** (both are public, one-way actions needing the owner's credentials — `docs/zero_install.md` gives the two remaining commands). Built and tested up to the upload: once published, `uvx interface-adjudicator` will start the MCP server and `uvx interface-adjudicator-web` the web client with no clone and no virtualenv; today the same works from a locally built wheel. `server.json` describes the server in the MCP registry's schema with both stdio and streamable-HTTP transports; and the demo scripts finally have POSIX counterparts, so Linux and macOS can run the demo |
| **The loop decides its own next action** (`agent/run_agent.py`, [`results/adaptive_loop.md`](results/adaptive_loop.md)) | v1 planned once and followed a scripted tool order, with the debate fired by a rule. Now the evidence state is fed back after every tool return, the agent picks the next action from it, the stop is its own (or the budget ceiling), repeated identical calls are refused, and every decision and its reason are in the run log. **Measured against the scripted loop on the same cases and the same scoring, it scored lower, not higher**, at the same rounds and the same cost — the figures are in the results table above, under "Self-directed loop vs the scripted loop", with the command that reproduces them. The comparison is kept, both loops are kept, and on this benchmark the scripted one is still the better-scoring of the two |
| **Retrieval fixed after it was measured properly** (`scripts/diagnose_retrieval.py`, [`results/retrieval_diagnosis.md`](results/retrieval_diagnosis.md)) | the first measurement reported dense recall@5 of 0.00 and concluded the dense arm contributed nothing. The diagnosis holds each factor fixed in turn and attributes that figure to **the corpus**: `search_pubmed` sent no sort order, so PubMed returned the newest papers naming both proteins and the structural papers that state interface residues never arrived — on that corpus dense recall stays 0.00 under every labelling rule. Two further defects were real but are not what produced the number: the relevance labels counted any number range as a residue range, and the query was embedded without the model's instruction prefix. With the corpus fixed the dense arm leads, and reranking helps where it used to hurt. An earlier draft of the report blamed the labels; the attribution table did not support it and the claim was withdrawn. The earlier numbers are superseded, not reinterpreted |
| **Retrieval pipeline for the literature** (`agent/rag.py`, `docs/rag_pipeline.md`) | the old path handed the model a block of abstract text and took its prose on trust. Now: parse → chunk → embed into a local FAISS index → hybrid (dense + keyword) retrieval → cross-encoder rerank → answer citing only retrieved passages, with every citation checked afterwards. Each stage has its own switch and its own number in [`results/rag_metrics.md`](results/rag_metrics.md). **Scope: this is the path `agent/literature.py` takes, used by the report/dossier and the evaluation. The ReAct loop's own `search_literature` tool still hands the model raw abstracts, so the agent's literature evidence is not yet RAG-grounded** |
| **Network-layer error injection** (`agent/error_injection.py`) | the data-injection suite tested bad *values*; this tests bad *connections* — timeout, reset, 429, half-written body |
| **Live PDBe query wired in** | v1 described it but did not call it; the README status now matches the code |
| **Dify access** (`docs/openapi.json`, `docs/dify_setup.md`, `docs/user_guide.md`) | lets non-technical scientists use it through the existing API |
| **Business case** (`docs/business_case.md`) | manual vs agent workflow, cost and time per run, risks |

The FAT10–MAD2 finding is unchanged: the MD interface (C-terminal) and the literature/NMR
expectation (UBL1 6–81) are reported as a contradiction, without declaring a winner.

### What the partner-interface source changed, measured

<!-- GENERATED:T6EFFECT:START -->
Three live benchmark runs, model `deepseek-chat`, 5 pairs x 3 runs, same scoring rule (`python scripts/run_benchmark.py --runs 3`; the run files are in [`results/t6_runs/`](results/t6_runs/)).

| run | agent | no-tool baseline | agent protein hits | agent runs that errored |
|---|---|---|---|---|
| before `get_partner_interfaces` | 0.467 | 0.700 | 14/30 | 0 |
| with `get_partner_interfaces` | 0.800 | 0.633 | 24/30 | 1 |
| after the malformed-tool-call fix | 0.867 | 0.633 | 26/30 | 0 |

The agent moved **+0.400** (0.467 -> 0.867) and the no-tool baseline **-0.067** (0.700 -> 0.633). Nothing in the baseline's path was changed between these runs, so its movement is the run-to-run variance of the model's own answers at this sample size. Read the agent's change against that, not against zero.

Two changes sit between the first run and the last and both are reported rather than one credited: the new evidence source, and a fix that stops a wrongly-argued tool call from ending a run (`agent/run_agent.py` now hands the error back to the model). Cases that moved: `b2cl1_bak` 0.500 -> 0.667, `cdk2_ccna2` 0.333 -> 1.000, `mdm2_p53` 0.667 -> 1.000, `rash_raf1` 0.167 -> 1.000.
<!-- GENERATED:T6EFFECT:END -->

### Results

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

**The agent scores +0.033 above the no-tool baseline** (0.767 vs 0.733). Read neither number as interface accuracy on its own: a prediction counts as a hit when it is no longer than 2x the true interface *span*, so for a spread-out interface that limit can exceed the whole protein and a near-whole-chain guess passes. Which hits came from wide guesses, and how this run compares with the previous one, are in [`results/baseline_snapshot.md`](results/baseline_snapshot.md); the per-verdict breakdown is in [`results/failure_analysis.md`](results/failure_analysis.md).

Full table (stability, latency, cost): [`results/benchmark.md`](results/benchmark.md).
<!-- GENERATED:BENCHMARK:END -->

How to read it: the baseline is the same model answering from memory, so a classic
complex it has seen in training can score well without any tools; the agent-minus-baseline
gap is what the tools add. Few pairs and few runs per pair make a small sample: the numbers
are indicative, not statistically established. Regenerate with
`python scripts/run_benchmark.py` then `python scripts/generate_docs.py`.

## Honest status — real vs cited vs pending

| Component | Status |
| --- | --- |
| ReAct agent loop (LLM plans, calls tools, reasons, in a loop) | ✅ real |
| 100 ns MD contact occupancy (per-residue MAD2 contact fraction) | ✅ real evidence (own Amber run, done on an HPC node in June 2026); the trajectory and raw outputs can no longer be accessed — only the committed scores, the analysis scripts and the raw session record remain (see *MD provenance* below) |
| `validate_residues` vs the real UniProt O15205 sequence | ✅ real · ✅ the MD residue labels were checked against the live UniProt sequence on 2026-09-26 (`live` test passed) |
| PDBe retrieval — `fetch_structures` queries the PDBe MCP search server live (`uvx pdbe-mcp-server`) and falls back to a verified FAT10 snapshot (6GF1, 6GF2, 2MBE, 7PYV) when `uvx` or the network is unavailable | ✅ snapshot entries are genuine FAT10 structures (none are FAT10:MAD2 complexes — none exist) · ✅ the live path is wired, unit-tested, and its `live` test passed against PDBe on 2026-09-26 (local machine; see `docs/progress.md`) |
| FAT10 domain boundaries (UBL1 6–81, UBL2 90–163) | ✅ verified from the UniProt feature table |
| Expected binding region (MAD2 → UBL1) | 📚 cited (Theng et al. 2014 PNAS; NMR PDB 2MBE) — not derived here |
| Multi-agent debate + calibrated judge | ✅ real mechanism |
| Weak-vs-strong model comparison | ✅ real mechanism |
| Benchmark over protein pairs with experimental complexes (agent vs no-tool baseline) | ✅ real live run; scores in the generated results table (small sample, indicative only) |
| Error injection on FAT10–MAD2 | ✅ real live run against UniProt; it also reports what is *not* detected (fabricated score values on real residue labels) |
| Dify integration (`docs/dify_setup.md`) | ⏳ documented and the API schema is tested, but not walked through on a real Dify install |
| AFM / HADDOCK / PISA per-residue scores | ⏳ pending — no team data yet; reported as `pending`, never faked |
| Which side (MD vs literature) is correct | ❌ unknown — no experimental complex; the pipeline recommends a test |

## Quickstart

### Run the API (Docker)

```bash
docker compose up --build          # serves on http://localhost:8000
# or:
docker build -t fat10-adjudicator .
docker run -p 8000:8000 -e DEEPSEEK_API_KEY=sk-... fat10-adjudicator
```

### Run the API (local)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn api.main:app --reload      # http://localhost:8000/docs
```

| Endpoint | Needs key? | What it does |
| --- | --- | --- |
| `GET /` | no | the single-page web client (see below) |
| `GET /info` | no | service description and endpoint list |
| `GET /api/cases`, `POST /api/run` | run needs the key | the JSON API behind the web page |
| `GET /health` | no | liveness + whether the LLM is configured |
| `GET /evidence` | no | real MD occupancy + expected region + the deterministic conflict flag |
| `POST /adjudicate` | yes | run the autonomous investigator agent end-to-end |
| `POST /debate` | yes | run the multi-agent debate and return the judge's verdict |
| `GET /docs` | no | interactive OpenAPI docs |

### Web client

A single plain-HTML page, served by the same FastAPI app (no extra dependency, no external assets).

```bash
export DEEPSEEK_API_KEY=...             # needed to run a query; the page itself loads without it
uvicorn api.main:app --host 127.0.0.1 --port 8000
# then open http://localhost:8000/      (with Docker: docker compose up --build, same address)
```

Pick a preset case or type two UniProt accessions and press "Run". The page shows a
plain-language conclusion, an evidence table where every row is labelled **Live**,
**Cited** or **Pending**, and the time and cost of that query. The page is
bilingual: English by default, with a Chinese switch at the top right (the answer is returned in both
languages, so switching does not re-run the query). Each "points to watch" item is one plain sentence: the
first ones are computed by code from the tool outputs (for FAT10–MAD2, the MD contact residues are compared with the
literature-expected 6–81 region), the rest are a model rewording of the agent's own flags (one extra model call;
a deterministic check requires the numbers, residue names and acronyms to match and the wording to stay close, else a
generic sentence is shown). The original wording is under a collapsible "Technical details". Interface residues are
listed in sequence order.

### Run the pipeline directly (CLI)

```bash
export DEEPSEEK_API_KEY=...
python -m agent.run_agent          # autonomous agent  → outputs/agent_report.md (+ trace)
python -m agent.debate             # multi-agent debate → outputs/debate_report.md
python -m agent.compare            # weak-vs-strong     → outputs/agent_compare.md
python analysis/adjudicate_md.py   # deterministic conflict check (no key, no network)

pytest -q                                             # offline tests, no key
pytest --run-live                                     # + network tests
python scripts/run_benchmark.py --dry-run             # plumbing check with a fake client (not accuracy)
python scripts/run_benchmark.py --cases benchmark/ --runs 3   # live benchmark (needs the key)
python scripts/run_error_injection.py                 # FAT10-MAD2 error injection (needs network)
python scripts/generate_docs.py                       # refresh README results + business case numbers
```

### Dify demo (Windows)

`docker-compose.yml` also runs the MCP server (`docs/mcp.md`) as its own `mcp` service, alongside
`adjudicator` (the web client above): both `restart: unless-stopped`, so once started neither
needs a terminal window kept open.

```powershell
copy .env.example .env      # fill in DEEPSEEK_API_KEY (optional; see docs/dify_setup.md, A2)
docker compose up -d --build
```

For the full Dify integration (self-hosted Dify + this repo's MCP server, one-time setup then
everyday use), see `docs/dify_setup.md`. Once that one-time setup is done,
`scripts\start_demo.bat` and `scripts\stop_demo.bat` (double-click, or run from `cmd`; no
PowerShell needed) start and stop Dify's containers and this repository's containers together,
waiting until Dify, the MCP server and the web client all respond before printing their URLs.

## Repository layout

```
agent/       ReAct agent: llm_client, tools, structures (PDBe MCP client),
             literature (PubMed), debate (advocates + judge), run_agent, compare;
             v2: cases, leakage, scoring, baseline, benchmark, error_injection, runlog
cases/       the FAT10–MAD2 case (cases/fat10_mad2.yaml)
benchmark/   benchmark pairs (generated by scripts/make_benchmark_cases.py)
results/     run log, benchmark and error-injection outputs (script-generated)
scripts/     run_benchmark, run_error_injection, export_openapi, generate_docs, ...
tests/       offline test suite (pytest -q)
docs/        current state, benchmark design + evidence, Dify setup, user guide, business case
analysis/    MD → per-residue scores, deterministic adjudication, HTML report, figure render
api/         FastAPI service (api.main:app)
skills/      Agent role prompts as loadable Markdown files (investigator, advocates, judge)
notebooks/   Executable walkthrough of the pipeline
FLOW.md      Architecture diagrams
```

## Data provenance & limitations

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
  126–205 (`live` test `tests/test_md_raw_record.py`, run on 2026-09-26; details in `docs/progress.md`).
  The other residues of the topology are not shown in the record and are not checked.
- The file name `interface_occupancy.cpptraj` was inherited from a template; the system is FAT10–MAD2.
- The "AlphaFold docked the flexible C-terminal tail" explanation is a **hypothesis**,
  not proven; confirming it needs AF3's own ipTM/PAE at that interface.
