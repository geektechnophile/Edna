#!/usr/bin/env bash
# Edna — stop ALL components (docker compose down in avatar-ui/).
# Start everything again with ./start-edna.sh.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$SCRIPT_DIR"
COMPOSE_DIR="$REPO_ROOT/avatar-ui"

WITH_VOLUMES=0

usage() {
  cat <<'EOF'
Usage: ./stop-edna.sh [--volumes]

Stops the whole Edna stack (docker compose down in avatar-ui/).

  --volumes, -v  also delete volumes (hf-cache model cache — next start
                 re-downloads BGE-M3/CLIP models, slow). Default: keep.
  -h, --help     this help

Data in host Supabase/Ollama is untouched either way.
Start everything with ./start-edna.sh. Full guide: BUILD_AND_RUN.md
EOF
}

for arg in "$@"; do
  case "$arg" in
    --volumes|-v) WITH_VOLUMES=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown option: $arg" >&2; usage >&2; exit 2 ;;
  esac
done

command -v docker >/dev/null 2>&1 || {
  echo "ERROR: docker not found in PATH — nothing to stop via compose." >&2
  exit 1
}
docker info >/dev/null 2>&1 || {
  echo "ERROR: docker daemon is not running (already stopped?)." >&2
  exit 1
}

cd "$COMPOSE_DIR"
[ -f docker-compose.yml ] || {
  echo "ERROR: $COMPOSE_DIR/docker-compose.yml not found — run from a full Edna checkout." >&2
  exit 1
}

if [ "$WITH_VOLUMES" -eq 1 ]; then
  echo "WARNING: --volumes deletes the hf-cache model cache; next start re-downloads models." >&2
  echo "==> docker compose down -v"
  docker compose down -v
else
  echo "==> docker compose down"
  docker compose down
fi

echo "Edna stopped. (Supabase + Ollama on the host are untouched; hf-cache volume kept.)"
echo "Start again anytime with ./start-edna.sh"
