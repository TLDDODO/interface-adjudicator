#!/usr/bin/env bash
# Starts the demo on Linux and macOS: this repo's containers (the MCP server + the web
# client, both in docker-compose.yml, both restart: unless-stopped) and, if it is deployed,
# Dify. The Windows equivalent is scripts/start_demo.bat; this script does the same things
# in the same order so the two stay comparable.
#
#   ./scripts/start_demo.sh            # repo containers, and Dify if $DIFY_DIR exists
#   ./scripts/start_demo.sh --no-dify  # repo containers only
#
# Dify is optional: unlike the .bat, a missing Dify directory is not an error here, because
# the repo's own demo (web client + MCP server) is useful on its own. One-time Dify setup is
# in docs/dify_setup.md, sections A1 and A3-A6.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIFY_DIR="${DIFY_DIR:-$HOME/dify/docker}"
WANT_DIFY=1
[[ "${1:-}" == "--no-dify" ]] && WANT_DIFY=0

have() { command -v "$1" >/dev/null 2>&1; }

compose() {
  if docker compose version >/dev/null 2>&1; then docker compose "$@"
  elif have docker-compose; then docker-compose "$@"
  else echo "Neither 'docker compose' nor 'docker-compose' is available." >&2; return 1
  fi
}

wait_for() {  # wait_for <url> <label>
  local url="$1" label="$2" tries=0
  echo "Waiting for $label ($url) ..."
  until curl -fsS -o /dev/null --max-time 5 "$url" 2>/dev/null; do
    tries=$((tries + 1))
    if (( tries >= 100 )); then
      echo "  WARNING: $label did not respond in time. Check 'docker compose ps' and"
      echo "  'docker compose logs' in the relevant directory."
      return 0                                   # a warning, not a failure, as in the .bat
    fi
    sleep 3
  done
  echo "  $label is up."
}

echo "== 1/3: Docker =="
if ! have docker; then
  echo "Docker is not installed. Install Docker Engine (Linux) or Docker Desktop (macOS)," >&2
  echo "or run without containers:  pip install -r requirements.txt && python -m api.cli" >&2
  exit 1
fi
if ! docker info >/dev/null 2>&1; then
  # There is no reliable cross-distro way to start the daemon, and doing it needs root, so
  # say what to run rather than guessing. The .bat can start Docker Desktop; we cannot.
  echo "The Docker daemon is not responding. Start it and re-run:" >&2
  echo "  Linux:  sudo systemctl start docker       macOS:  open -a Docker" >&2
  exit 1
fi
echo "Docker is running."

if (( WANT_DIFY )) && [[ -d "$DIFY_DIR" ]]; then
  echo "Starting Dify in $DIFY_DIR ..."
  (cd "$DIFY_DIR" && compose up -d)
elif (( WANT_DIFY )); then
  echo "No Dify deployment at $DIFY_DIR; skipping it (see docs/dify_setup.md section A1)."
  echo "Set DIFY_DIR=... if yours is elsewhere, or pass --no-dify to silence this."
fi

echo
echo "== 2/3: this repo's containers (MCP server + web client) =="
cd "$REPO_DIR"
if [[ ! -f .env && -f .env.example ]]; then
  cp .env.example .env
  echo "No .env found; copied .env.example. Add DEEPSEEK_API_KEY to it if you want"
  echo "run_adjudication and the paid queries to work, then re-run this script."
fi
compose up -d

echo
echo "== 3/3: waiting for the services =="
[[ -d "$DIFY_DIR" ]] && (( WANT_DIFY )) && wait_for "http://localhost" "Dify"
wait_for "http://127.0.0.1:8765/mcp" "MCP server"
wait_for "http://127.0.0.1:8000/" "Web client"

echo
echo "== URLs =="
echo "Web client:  http://127.0.0.1:8000/"
echo "MCP server:  http://127.0.0.1:8765/mcp   (in Dify, add it as http://host.docker.internal:8765/mcp)"
[[ -d "$DIFY_DIR" ]] && (( WANT_DIFY )) && \
  echo "Dify:        http://localhost   (first run: create the admin account at http://localhost/install)"
echo
echo "To stop what this started: ./scripts/stop_demo.sh"
