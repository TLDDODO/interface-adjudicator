# Interface Adjudicator

[![PyPI](https://img.shields.io/pypi/v/interface-adjudicator)](https://pypi.org/project/interface-adjudicator/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![tests](https://github.com/TLDDODO/interface-adjudicator/actions/workflows/tests.yml/badge.svg)](https://github.com/TLDDODO/interface-adjudicator/actions/workflows/tests.yml)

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
enlarging the candidate pool on its own changed nothing. The full table is in
[`docs/results.md`](docs/results.md); the scoring rule and the baseline's training-data caveat
are in [`docs/benchmark_design.md`](docs/benchmark_design.md).

![FAT10–MAD2 interface: the persistent MD contacts (red) sit on FAT10's C-terminal region — outside the NMR-expected UBL1 binding site (blue). MAD2 in grey.](interface_labeled.png)

The 100 ns MD (run on an AlphaFold3 starting model) puts the persistent FAT10–MAD2
interface on FAT10's **C-terminal region**, while the literature/NMR expects MAD2 to bind
FAT10's **N-terminal UBL1 domain (residues 6–81)**. Every persistent contact falls
*outside* the expected region, so the deterministic check **flags the model** and the
debate recommends an experiment — it does not pronounce the MD "right" or the literature
"wrong." The agent reports the **contradiction as a fact without declaring a winner**,
because no experimental FAT10–MAD2 complex exists to serve as ground truth.

That MD is a one-off: it ran on an HPC node in June 2026 and **the trajectory and raw outputs
no longer exist**, so the occupancy numbers cannot be re-derived from this repository, and two
limits on how to read them are now permanent. What survives, how the simulated system's
identity was checked against UniProt, and both limits are in
[`docs/status.md`](docs/status.md#md-provenance).

## Quick Start

```bash
uvx --from interface-adjudicator interface-adjudicator-web   # http://127.0.0.1:8000/
```

`DEEPSEEK_API_KEY` is optional: the evidence tools and `/health` work without it; running
an adjudication or a debate does not. From a clone, Docker, or a local Python install, see
[`docs/zero_install.md`](docs/zero_install.md) and [`docs/api.md`](docs/api.md).

## Claude Desktop

Published package, no clone required. Put this in `claude_desktop_config.json` and restart
Claude Desktop:

```json
{
  "mcpServers": {
    "interface-adjudicator": {
      "command": "uvx",
      "args": ["interface-adjudicator"],
      "env": { "DEEPSEEK_API_KEY": "<your key>" }
    }
  }
}
```

The longer Windows clone-based config is in [`docs/mcp.md`](docs/mcp.md).

## Documentation

- [Zero-install / `uvx`](docs/zero_install.md) — published package, Docker, local Python
- [Results](docs/results.md) — full generated tables
- [Architecture](docs/architecture.md) — the ReAct loop, reliability checks
- [API, CLI, Docker](docs/api.md) — endpoints and other ways to run
- [MCP server](docs/mcp.md) — stdio and streamable HTTP
- [Dify](docs/dify_setup.md) — chat UI for people who do not write code
- [User guide](docs/user_guide.md) — for scientists
- [v1 → v2 history](docs/history.md) — what was added and why
- [Honest status](docs/status.md) — real vs cited vs pending, MD provenance
- [Benchmark design](docs/benchmark_design.md) — scoring rule and leakage controls
- [Business case](docs/business_case.md)

## License

MIT. See [LICENSE](LICENSE).
