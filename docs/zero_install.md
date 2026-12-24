# Running this without installing anything (T8)

Three ways in, in order of how little you have to have on the machine. The numbers here come
from [`results/cold_start.json`](../results/cold_start.json), written by
`python scripts/measure_cold_start.py`; see the README's key-results table.

## 1. `uvx` — no clone, no virtualenv, nothing left behind

```bash
# once the package is published (see "Not done yet" below):
uvx interface-adjudicator-web            # web client at http://127.0.0.1:8000/
uvx interface-adjudicator                # the MCP server on stdio (Claude Desktop)
uvx interface-adjudicator --transport http --port 8765   # streamable HTTP (Dify)

# today, from a clone:
python -m build --wheel
uvx --from ./dist/*.whl interface-adjudicator-web
```

`uvx` resolves the package into a throwaway environment and runs it. The web entry point
binds `127.0.0.1` unless `--host` says otherwise, so nothing is exposed to the network by
accident. `DEEPSEEK_API_KEY` is optional: the evidence tools and `/health` work without it,
running an adjudication or a debate does not.

## 2. Docker Compose — the full demo

```bash
./scripts/start_demo.sh          # Linux and macOS
scripts\start_demo.bat           # Windows
./scripts/stop_demo.sh           # stop, keeping the containers and their data
```

Until this step only the `.bat` existed, so Linux and macOS could not run the demo at all.
The two now drive the same services in the same order: the repository's own containers (the
web client on `127.0.0.1:8000`, the MCP server on `127.0.0.1:8765/mcp`) and, if it is
deployed, Dify. The POSIX script treats Dify as optional — a missing deployment is a message,
not an error, because the repository's own demo stands on its own — and `--no-dify` skips it
outright. It cannot start Docker for you the way the `.bat` starts Docker Desktop; there is no
portable way to do that, so it prints the command for your platform instead.

## 3. A plain Python install

```bash
pip install -r requirements.txt
pip install -r requirements-rag.txt      # optional: the retrieval pipeline (docs/rag_pipeline.md)
python -m api.cli                        # or: python -m mcp_server
```

## Discoverability: `server.json`

[`server.json`](../server.json) describes this server in the MCP registry's schema
(`2025-12-11`), under the name `io.github.TLDDODO/interface-adjudicator`. It declares both
transports the step asks for: a PyPI package run over **stdio** with `uvx` as the runtime
hint, and a **streamable-http** remote on `127.0.0.1:8765/mcp` — localhost, matching what
`docs/mcp.md` promises. `DEEPSEEK_API_KEY` is declared as an optional secret with no value in
the file. `tests/test_t8_packaging.py` checks the naming rule, the required fields, both
transports, the version agreeing with `pyproject.toml`, and that no secret value is present.

## Not done yet, and why

**The package is not published to PyPI, and `server.json` is not submitted to the MCP
registry.** Both are one-way, public actions taken in your name — publishing a version number
to PyPI cannot be undone, and the registry namespace `io.github.TLDDODO` has to be claimed by
you through GitHub authentication, which this session cannot do on your behalf. Everything up
to the upload is finished and tested: the wheel builds, both console scripts work from it in a
clean environment, and the data files the agent reads at run time are carried inside it (which
is how `api/index.html` was found missing — the server started, `/health` answered 200 and `/`
answered 500).

### Everything that could be prepared, is

Run this first. It checks the release and stops before anything public:

```bash
python scripts/verify_release.py
```

It verifies 26 things — that `pyproject.toml`, `server.json` and every `packages[]` entry carry
the same version; that the metadata PyPI requires is present and both console scripts are
declared; that `server.json` validates against the published registry schema with both `stdio`
and `streamable-http` declared and no secret values in it; that the built wheel actually
contains the five data files the agent reads at run time (this is the check that catches the
`api/index.html` case); and that `twine check` passes on the sdist and the wheel. It exits
non-zero if any of them fails, and prints the two remaining commands if they all pass.

Two of its checks exist because the registry would otherwise reject the server **after** the
PyPI upload, which cannot be undone:

- **`mcp-name: io.github.TLDDODO/interface-adjudicator` must appear in the README**, which
  becomes the package description on PyPI. That string is how the registry verifies you own
  the PyPI package. It is in this repository's `README.md` as an HTML comment, under the
  tagline. The token has to be followed by a newline, whitespace, an HTML tag or `-->` —
  glued to a trailing full stop it does not match.
- **`description` in `server.json` must be at most 100 characters.** Ours is 81.

Both come from the registry's own `docs/modelcontextprotocol-io/package-types.mdx`, section
"PyPI Packages → Ownership Verification", read on 2026-12-24.

### The two commands that need your credentials

These are not run by the agent and not run by the script. Both are public and one-way.

```bash
# 0. install the registry's publisher CLI (macOS/Linux; or: brew install mcp-publisher)
curl -L "https://github.com/modelcontextprotocol/registry/releases/latest/download/mcp-publisher_$(uname -s | tr '[:upper:]' '[:lower:]')_$(uname -m | sed 's/x86_64/amd64/;s/aarch64/arm64/').tar.gz" | tar xz mcp-publisher && sudo mv mcp-publisher /usr/local/bin/
mcp-publisher validate server.json     # local check, publishes nothing

# 1. PyPI — needs your PyPI API token
python -m build                        # sdist + wheel into dist/
python -m twine upload dist/*

# 2. the MCP registry — needs your GitHub account, to claim io.github.TLDDODO
mcp-publisher login github
mcp-publisher publish
```

`mcp-publisher login github` opens a GitHub device-code flow in your browser; it is what proves
the `io.github.TLDDODO` namespace is yours, and it is the reason this session cannot do it for
you. Publish to PyPI **before** the registry, because the registry reads the `mcp-name` string
from the uploaded package's description.

To check it worked: `pip index versions interface-adjudicator`, then
`uvx interface-adjudicator-web` from a directory that is not this repository, and open
`http://127.0.0.1:8000/` — a 200 on `/health` is not enough, the homepage must render.

After that, `uvx interface-adjudicator` works with no clone and no build, and the cold start
would drop from three steps to two — not measured, because the published path has not been
run. The only measured figure is the local-wheel one in
[`results/cold_start.json`](../results/cold_start.json).
