# Architecture

**A hand-written ReAct loop — no LangChain, no LangGraph, no agent framework of any kind.**
That is a deliberate choice: the loop is about 200 lines in
[`agent/run_agent.py`](../agent/run_agent.py), so every tool call, retry and guard is readable
and testable. The tools and their JSON schema are in [`agent/tools.py`](../agent/tools.py).

The loop decides its own next move. After every tool returns, the current evidence state —
what has been collected, each item labelled live / cited / pending, and which protein still
has nothing supporting it — goes back to the model, which chooses the next tool, the debate,
or to stop; the run log records that choice and the reason for it. It stops when the agent
submits, or at the per-run ceiling in [`config/budgets.yaml`](../config/budgets.yaml), not after
a fixed number of rounds. `AGENT_ADAPTIVE=0` switches back to the scripted flow.
**On the benchmark this did not improve the score** — the measurement is in
[`results/adaptive_loop.md`](../results/adaptive_loop.md) and in [the results table](results.md).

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

The four mechanisms worth reading first:

| mechanism | where | what it does |
|---|---|---|
| **Trajectory logging** | [`agent/runlog.py`](../agent/runlog.py) → [`results/runs.jsonl`](../results/runs.jsonl) | one JSON line per run: model, tokens, cost, wall clock, the ordered tool list, and each call's own latency and result size. `agent/run_agent.py` also returns the full transcript, which the web client and `analysis/` render. |
| **Error injection** | [`agent/error_injection.py`](../agent/error_injection.py) → [`scripts/run_error_injection.py`](../scripts/run_error_injection.py) | deliberately corrupt inputs (shifted residue numbering, residues past the sequence end, fabricated MD scores, a wrong accession) and network faults (timeout, reset, 429, truncated JSON), counting what is caught versus what passes through. |
| **Leakage prevention** | [`agent/leakage.py`](../agent/leakage.py) | keeps a benchmark pair's own experimental complex out of everything the agent can see — PDBe entries, PubMed PMIDs, and a final `guard()` over tool output. [`benchmark_design.md`](benchmark_design.md) §5 has the method and the residual risks. |
| **Abstention** | [`agent/tools.py`](../agent/tools.py) (`_pending`), [`agent/cases.py`](../agent/cases.py) (ipTM bands), [`analysis/build_report.py`](../analysis/build_report.py) (`insufficient`) | no data returns `pending` with a reason, never a placeholder number; a low-ipTM model is routed to `unresolved` instead of being analysed; and a dossier line with no PDB ID or PMID is marked `pending` rather than asserted. The FAT10–MAD2 verdict itself abstains: the MD-versus-literature conflict is reported as a contradiction with no winner. |

## Reliability checks on a predicted interface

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

See also [FLOW.md](../FLOW.md) for the mermaid diagrams.
