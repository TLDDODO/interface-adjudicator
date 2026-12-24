#!/usr/bin/env bash
# Stops what scripts/start_demo.sh started. Uses "compose stop", not "down": the containers
# and their data are kept so start_demo.sh can bring them back quickly. To remove them as
# well, run "docker compose down" by hand in each directory.
# The Windows equivalent is scripts/stop_demo.bat.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIFY_DIR="${DIFY_DIR:-$HOME/dify/docker}"

compose() {
  if docker compose version >/dev/null 2>&1; then docker compose "$@"
  elif command -v docker-compose >/dev/null 2>&1; then docker-compose "$@"
  else echo "Neither 'docker compose' nor 'docker-compose' is available." >&2; return 1
  fi
}

echo "== Stopping this repo's containers (MCP server + web client) =="
(cd "$REPO_DIR" && compose stop)

echo
if [[ -d "$DIFY_DIR" ]]; then
  echo "== Stopping Dify (containers and data are kept) =="
  (cd "$DIFY_DIR" && compose stop)
else
  echo "No Dify deployment at $DIFY_DIR; skipping."
fi

echo
echo "Done."
