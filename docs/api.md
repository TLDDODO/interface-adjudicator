# API, CLI, and other ways to run

The fastest path is the published package: see the [README Quick Start](../README.md#quick-start)
and [`zero_install.md`](zero_install.md). This page covers Docker, a local Python install,
the HTTP API, the web client, and the command-line pipeline.

## Run the API (Docker)

```bash
docker compose up --build          # serves on http://localhost:8000
# or:
docker build -t interface-adjudicator .
docker run -p 8000:8000 -e DEEPSEEK_API_KEY=sk-... interface-adjudicator
```

## Run the API (local)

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

## Web client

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

<img src="img/web_client.png" alt="The web client after a completed FAT10-MAD2 run: the step-by-step timeline, the conclusion with points to watch, and the evidence table with live/cited/pending labels." width="640">

*The web client (`docker compose up -d`, then `http://127.0.0.1:8000/`) after a real FAT10–MAD2
run: the completed step-by-step timeline, the conclusion, and the evidence table.*

## Run the pipeline directly (CLI)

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
python scripts/generate_docs.py                       # refresh generated results + business case numbers
```

## From source, with the demo scripts

```bash
git clone https://github.com/TLDDODO/interface-adjudicator.git && cd interface-adjudicator
cp .env.example .env     # optional: add DEEPSEEK_API_KEY
./scripts/start_demo.sh  # add --no-dify to start only this repo's containers
```

On Windows:

```powershell
git clone https://github.com/TLDDODO/interface-adjudicator.git
cd interface-adjudicator
copy .env.example .env   # optional: add DEEPSEEK_API_KEY
scripts\start_demo.bat   # or: docker compose up -d --build
```

- Web client: **http://127.0.0.1:8000/** — pick a preset or type a protein pair, press Run.
- Dify (if deployed separately, see [`dify_setup.md`](dify_setup.md)): **http://localhost**

No terminal window needs to stay open; both containers `restart: unless-stopped`.

## Dify

`docker-compose.yml` also runs the MCP server ([`mcp.md`](mcp.md)) as its own `mcp` service, alongside
`adjudicator` (the web client above): both `restart: unless-stopped`, so once started neither
needs a terminal window kept open.

For the full Dify integration (self-hosted Dify + this repo's MCP server, one-time setup then
everyday use), see [`dify_setup.md`](dify_setup.md). Once that one-time setup is done,
`scripts\start_demo.bat` and `scripts\stop_demo.bat` (double-click, or run from `cmd`; no
PowerShell needed) start and stop Dify's containers and this repository's containers together,
waiting until Dify, the MCP server and the web client all respond before printing their URLs.

<img src="../integrations/dify/dify_q2.png" alt="The same agent answering through Dify: a full investigation of FAT10-MAD2, reporting the MD-vs-literature contradiction without picking a side." width="640">

*The same agent answering through [Dify](dify_setup.md).*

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
docs/        architecture, results, history, API, Dify setup, user guide, business case
analysis/    MD → per-residue scores, deterministic adjudication, HTML report, figure render
api/         FastAPI service (api.main:app)
skills/      Agent role prompts as loadable Markdown files (investigator, advocates, judge)
notebooks/   Executable walkthrough of the pipeline
FLOW.md      Architecture diagrams
```
