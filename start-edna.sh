#!/usr/bin/env bash
# Edna — build & start ALL components (Docker Compose: ui + server + mcp).
# Ollama and Supabase stay on the host (see BUILD_AND_RUN.md).
# Stop everything with ./stop-edna.sh.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$SCRIPT_DIR"
COMPOSE_DIR="$REPO_ROOT/avatar-ui"

SKIP_BUILD=0
DO_PULL=0

usage() {
  cat <<'EOF'
Usage: ./start-edna.sh [--skip-build] [--pull]

Builds (unless --skip-build) and starts the whole Edna stack via
docker compose in avatar-ui/: ui (frontend), server (avatar brain),
mcp (MCP server for other agents).

  --skip-build  reuse existing images, just `docker compose up -d`
  --pull        git pull --ff-only first, then build
  -h, --help    this help

Requires: Docker + Compose v2, avatar-ui/.env (created from
.env.example on first run — edit it, then re-run). Details:
BUILD_AND_RUN.md · production runbook: DEPLOY.md
Stop everything with ./stop-edna.sh.
EOF
}

for arg in "$@"; do
  case "$arg" in
    --skip-build) SKIP_BUILD=1 ;;
    --pull) DO_PULL=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown option: $arg" >&2; usage >&2; exit 2 ;;
  esac
done

# --- prechecks ------------------------------------------------------------
command -v docker >/dev/null 2>&1 || {
  echo "ERROR: docker not found in PATH." >&2
  echo "Install Docker (Desktop or Engine + compose plugin) first — see BUILD_AND_RUN.md prerequisites." >&2
  exit 1
}
docker info >/dev/null 2>&1 || {
  echo "ERROR: docker daemon is not running. Start Docker, then re-run." >&2
  exit 1
}
docker compose version >/dev/null 2>&1 || {
  echo "ERROR: 'docker compose' (v2 plugin) is not available." >&2
  exit 1
}

cd "$REPO_ROOT"
if [ "$DO_PULL" -eq 1 ]; then
  echo "==> git pull --ff-only"
  git pull --ff-only || echo "WARNING: git pull failed — continuing with current checkout." >&2
fi

cd "$COMPOSE_DIR"
[ -f docker-compose.yml ] || {
  echo "ERROR: $COMPOSE_DIR/docker-compose.yml not found — run from a full Edna checkout." >&2
  exit 1
}

if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created avatar-ui/.env from .env.example." >&2
  echo "EDIT IT FIRST (SUPABASE_DB_URL, EDNA_MCP_TOKEN, ports), then re-run ./start-edna.sh" >&2
  exit 1
fi

# ports for the final URLs (values in .env win; commented lines ignored)
UI_PORT="$(grep -E '^AVATAR_UI_PORT=' .env | tail -1 | cut -d= -f2 | tr -d ' \t\r' || true)"
MCP_PORT="$(grep -E '^EDNA_MCP_PORT=' .env | tail -1 | cut -d= -f2 | tr -d ' \t\r' || true)"
[ -n "$UI_PORT" ] || UI_PORT=8090
[ -n "$MCP_PORT" ] || MCP_PORT=8766

if ! grep -qE '^EDNA_MCP_TOKEN=.+' .env; then
  echo "WARNING: EDNA_MCP_TOKEN is not set in avatar-ui/.env — the MCP endpoint will be" >&2
  echo "UNAUTHENTICATED. Fine on localhost; set a token before exposing port ${MCP_PORT}." >&2
fi

if ! grep -qE '^CORPUS_HOST_DIR=.+' .env; then
  echo "NOTE: CORPUS_HOST_DIR is not set in avatar-ui/.env — ingestion will use ./corpus (avatar-ui/corpus)." >&2
  echo "For the Windows corpus folder add (WSL2 terminal): CORPUS_HOST_DIR=/mnt/d/CORPUS   (see BUILD_AND_RUN.md)" >&2
fi

# --- build + start ----------------------------------------------------------
if [ "$SKIP_BUILD" -eq 1 ]; then
  echo "==> docker compose up -d (skip build)"
  docker compose up -d
else
  echo "==> docker compose up -d --build (first build downloads images + wheels — can take several minutes)"
  docker compose up -d --build
fi

echo "==> waiting for server + mcp to become healthy (up to ~60s)..."
for _ in $(seq 1 12); do
  STATUS="$(docker compose ps --format '{{.Service}} {{.Status}}' 2>/dev/null || true)"
  if echo "$STATUS" | grep -q 'server.*healthy' && echo "$STATUS" | grep -q 'mcp.*healthy'; then
    break
  fi
  sleep 5
done

docker compose ps
cat <<EOF

Edna is starting:
  UI:    http://localhost:${UI_PORT}
  MCP:   http://localhost:${MCP_PORT}/mcp
  Logs:  cd avatar-ui && docker compose logs -f
  Stop:  ./stop-edna.sh

First run on a fresh database? Load the seed corpus once:
  cd avatar-ui && docker compose run --rm server bash -c "python rag/load_documents.py && python rag/chunker.py && python rag/embedder.py && python rag/load_chunks.py"

Full guide: BUILD_AND_RUN.md · Production runbook: DEPLOY.md
EOF
