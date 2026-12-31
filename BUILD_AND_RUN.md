# Edna — Build & Run All Components

Complete map of everything in this repo: what each component is, how to build
and run it (Docker, the default — or natively without Docker), in what order,
and how to verify each piece.

**Fastest path (Docker, whole stack):**
```bash
./start-edna.sh     # build + start ui + server + mcp   (from repo root)
./stop-edna.sh      # stop everything
```
Production-depth runbook (day-2 ops, troubleshooting): [DEPLOY.md](DEPLOY.md).
External-agent integration: [mcp_server/CLIENT_GUIDE.md](mcp_server/CLIENT_GUIDE.md).

## 1. Component map

| # | Component | Path | What it does | Port | Entry point |
|---|-----------|------|--------------|------|-------------|
| 1 | UI | `avatar-ui/` | React + TypeScript + Three.js 3D avatar chat (built with Vite, served by nginx in Docker) | **8090** (`AVATAR_UI_PORT`) · dev `5173` | `npm run dev` / `npm run build` |
| 2 | Brain server | `avatar-ui/server/edna_avatar_server.py` | WebSocket brain behind the UI: RAG answer via `rag/agent.py`, image analysis (VLM + OCR + CLIP), voice/audio WS | **8765** (internal in Docker) | `python avatar-ui/server/edna_avatar_server.py` |
| 3 | MCP server | `mcp_server/edna_mcp_server.py` | Exposes Edna tools (`ask_edna`, `search_corpus`, `analyze_image`, `ingest_drive_pending`, `ingestion_status`, `edna_health`) to other agents | **8766** (`EDNA_MCP_PORT`) or stdio | `python mcp_server/edna_mcp_server.py --transport streamable-http` |
| 4 | RAG pipeline | `rag/` | One-time jobs: load seed docs → chunk → embed (BGE-M3) → index into Supabase pgvector; `agent.py` CLI = the same brain without UI | — (jobs) | `load_documents.py → chunker.py → embedder.py → load_chunks.py` |
| 5 | Ingestion pipeline | `ingestion/ingest.py` | Incremental local-folder → corpus jobs: PENDING FILES FOR CORPUS → extract/OCR/CLIP-embed → index → COMPLETED/FAILED FILES FOR CORPUS with SHA-256 registry | — (job) | `python ingestion/ingest.py [--dry-run]` |
| 6 | Corpus data | `garment-knowledge/en/`, `garment-knowledge/te/` | 10 English + 10 Telugu topic documents (design brief → costing) | — | loaded by component 4 |
| 7 | Examples | `mcp_server/examples/` | Smoke clients for other projects: `python_client.py`, `langchain_agent.py`, `edna_connector.py` | — | see CLIENT_GUIDE |
| 8 | Dev tools | `avatar-ui/tools/` | `make-sw.mjs` (PWA service worker, runs at UI build), `check-offline.mjs`, Blender rig audit tools | — | `npm run check:offline` |
| — | **Ollama** (host) | external | Local LLM `qwen2.5:7b-instruct` (+ optional `llava` vision) | **11434** | `ollama serve` |
| — | **Supabase** (host/cloud) | external | Postgres + pgvector: documents, chunks, visuals, ingestion registry | **54322** local · pooler cloud | `supabase start` or cloud |

Startup order: **Supabase → schemas → corpus load (one-time) → Ollama models →
build → start services → open UI / connect agent.** Ingestion (5) can run
any time after the database schemas are applied (local folders — no cloud account needed).

## 2. Prerequisites (host)

| Tool | Needed for | Notes |
|------|-----------|-------|
| Git | everything | clone/pull the repo |
| Docker Engine/Desktop + Compose v2 | default path (§5) | the only way to build/run *all* components at once |
| Ollama + models | brain + MCP answers | `ollama pull qwen2.5:7b-instruct` required; `ollama pull llava` optional (vision) |
| Supabase | database | local: Supabase CLI (`supabase start`, port 54322) **or** a cloud project (session-pooler URI) |
| Python 3.12 + pip | native path (§6), corpus jobs | venv recommended per component |
| Node 22 + npm | native UI dev/build | Docker path builds the UI for you |
| `psql` | applying DB schemas (§4) | or use Supabase SQL editor |
| `tesseract-ocr` | ingestion OCR (native only) | Docker image includes it |
| Google service-account JSON | legacy Drive ingestion only (`--source drive`) | default ingestion is local folders — no Google account needed |

No GPU required — everything runs on CPU (LLM/embedding calls are slower,
hence the long client timeouts in the examples).

## 3. Configuration

All runtime config lives in **`avatar-ui/.env`** (never commit it):

```bash
cp avatar-ui/.env.example avatar-ui/.env   # then edit
```

| Variable | Used by | Default / example | Notes |
|----------|---------|-------------------|-------|
| `SUPABASE_DB_URL` | brain, MCP, RAG, ingestion | `postgresql://postgres:postgres@host.docker.internal:54322/postgres` | cloud: session-pooler URI from Supabase → Settings → Database |
| `OLLAMA_HOST` | brain, MCP | `http://host.docker.internal:11434` (Docker) · `http://localhost:11434` (native) | |
| `OLLAMA_MODEL` | brain, MCP | `qwen2.5:7b-instruct` | must be pulled via Ollama |
| `EDNA_VISION_MODEL` | brain, MCP image analysis | `llava` | or `qwen2.5-vl:7b`; `off` = OCR+CLIP only |
| `EDNA_AVATAR_TOKEN` | brain | unset = open | if set, UI must send it (`avatar-ui/public/config.json` → `"token"`) |
| `EDNA_MCP_TOKEN` | MCP server | unset = open | **set this** if 8766 is reachable beyond localhost: `openssl rand -hex 32` |
| `EDNA_MCP_PORT` | compose | `8766` | host port publishing the MCP endpoint |
| `AVATAR_UI_PORT` | compose | `8090` | host port for the UI |
| `CORPUS_HOST_DIR` | compose (ingestion) | `./corpus` | host corpus root bind-mounted at `/corpus`; Windows: `D:/CORPUS` (PowerShell) or `/mnt/d/CORPUS` (WSL2) |
| `CORPUS_LOCAL_ROOT` / `CORPUS_PENDING_DIR` etc. | ingestion (native) | auto-detect (`/corpus`, `/mnt/d/CORPUS`, `D:\CORPUS`) | per-folder overrides exist for all four folders |
| `GOOGLE_APPLICATION_CREDENTIALS` | ingestion (legacy `--source drive` only) | — | Drive mode only; local folders are the default |
| `EDNA_RAG_K` | MCP `ask_edna` | `6` | chunks retrieved per question |

Native-only (not in `.env.example`): brain bind `EDNA_AVATAR_HOST` /
`EDNA_AVATAR_PORT` (default `127.0.0.1:8765`), brain audio twin
`EDNA_AUDIO_PORT` (default `8766` — see §9 clash note), MCP stdio/HTTP
`EDNA_MCP_TRANSPORT` / `EDNA_MCP_HOST`, `EDNA_MCP_STUB=1` canned MCP demo.

Ingestion folders (default): the pipeline watches `PENDING FILES FOR CORPUS`
under the corpus root — `D:\CORPUS` on the operator's Windows host (set
`CORPUS_HOST_DIR=D:/CORPUS` in PowerShell or `/mnt/d/CORPUS` in a WSL2 terminal, set in `avatar-ui/.env`; mounted at `/corpus`),
`/mnt/d/CORPUS` for native WSL runs, `/corpus` in Docker. Completed files
move to `COMPLETED FILES FOR CORPUS`, failures to `FAILED FILES FOR CORPUS`
(+ `<name>.error.log`); `Garment Knowledge Corpus` is the manual/reference
sibling (not auto-processed). Legacy Google Drive mode: `--source drive`
with `GOOGLE_APPLICATION_CREDENTIALS`/`GOOGLE_DRIVE_ACCESS_TOKEN`.

## 4. Database setup (one-time)

Apply both schemas (idempotent), local Supabase form shown — cloud: swap in
your pooler URI, or paste the SQL into the Supabase SQL editor:

```bash
psql "postgresql://postgres:postgres@127.0.0.1:54322/postgres" -f rag/schema.sql
psql "postgresql://postgres:postgres@127.0.0.1:54322/postgres" -f ingestion/schema.sql
```

## 5. Build & run — Docker (default, all components)

```bash
./start-edna.sh            # build + start ui, server, mcp
./stop-edna.sh             # stop all (keeps volumes)
```

Manual equivalent:
```bash
cd avatar-ui
docker compose up -d --build
docker compose ps          # ui/server/mcp healthy
```

Services (from `avatar-ui/docker-compose.yml`):

| Service | Image built from | Published |
|---------|------------------|-----------|
| `ui` | `avatar-ui/Dockerfile` (node:22 build → nginx) | `http://localhost:${AVATAR_UI_PORT:-8090}` |
| `server` | `avatar-ui/server/Dockerfile` (python:3.12-slim, uv) | internal `:8765` |
| `mcp` | same server image | `http://localhost:${EDNA_MCP_PORT:-8766}/mcp` |
| `hf-cache` volume | — | BGE-M3/CLIP model cache (persists across rebuilds) |

First build downloads base images + Python wheels (torch CPU etc.) — several
minutes once; rebuilds are cache-fast. Ollama + Supabase stay on the host;
containers reach them via `host.docker.internal`.

**First run on a fresh database — load the seed corpus once** (10 EN + 10 TE
docs; first run also downloads the BGE-M3 embedding model):

```bash
cd avatar-ui
docker compose run --rm server bash -c "python rag/load_documents.py && python rag/chunker.py && python rag/embedder.py && python rag/load_chunks.py"
# expect: en=10, te=10
```

Then open `http://localhost:8090`, ask the avatar a garment question.

## 6. Build & run — natively (no Docker)

Per-component, each in its own terminal/venv. Start with §4 (schemas) and the
corpus pipeline, then the three long-running processes.

**6.1 Corpus pipeline (one-time jobs)** — from repo root, `SUPABASE_DB_URL` set:
```bash
pip install -r rag/requirements.txt          # in a venv
python rag/load_documents.py                 # expect: en=10, te=10
python rag/chunker.py
python rag/embedder.py                       # first run downloads BGE-M3
python rag/load_chunks.py
python rag/agent.py "Which GSM should I use for a hoodie and what does it cost?"   # smoke test
```

**6.2 Brain server** (port 8765):
```bash
pip install -r avatar-ui/server/requirements.txt
SUPABASE_DB_URL='postgresql://postgres:postgres@127.0.0.1:54322/postgres' \
OLLAMA_HOST='http://localhost:11434' \
  python avatar-ui/server/edna_avatar_server.py
```

**6.3 MCP server** (port 8766, or stdio):
```bash
pip install -r mcp_server/requirements.txt
SUPABASE_DB_URL='…' EDNA_MCP_TOKEN='<secret>' \
  python mcp_server/edna_mcp_server.py --transport streamable-http --port 8766
# no flags = stdio transport for local MCP hosts; EDNA_MCP_STUB=1 = canned demo (no DB/Ollama)
```

**6.4 UI** (dev server, proxies `/avatar-ws` to the brain on 8765):
```bash
cd avatar-ui && npm install && npm run dev         # http://localhost:5173
npm run build                                      # production bundle → dist/ (+ PWA SW)
npm run preview                                    # serve the build locally
```

**6.5 Corpus ingestion job** (any time; needs §4 schemas; local folders by default):
```bash
pip install -r ingestion/requirements.txt
# WSL native (Windows D: drive mounted): root auto-detects /mnt/d/CORPUS
python ingestion/ingest.py --dry-run      # list PENDING FILES FOR CORPUS, change nothing
python ingestion/ingest.py                # one pass: PENDING → index → COMPLETED/FAILED
# explicit root / legacy Drive mode:
python ingestion/ingest.py --local-root /mnt/d/CORPUS
python ingestion/ingest.py --source drive   # needs GOOGLE_APPLICATION_CREDENTIALS (see ingestion/README.md)
```

Client examples (`mcp_server/examples/`) run in the *caller's* venv — see
[mcp_server/CLIENT_GUIDE.md](mcp_server/CLIENT_GUIDE.md). Deps are never
installed into Edna's containers for agent-side code.

## 7. Verification checklist

| Component | Check | Expected |
|-----------|-------|----------|
| Ollama | `ollama list` | `qwen2.5:7b-instruct` present |
| Database | `psql "$SUPABASE_DB_URL" -c "select count(*) from garment_knowledge_documents;"` | `20` after corpus load |
| RAG brain (CLI) | `python rag/agent.py "Which GSM for a hoodie?"` | cited answer (e.g. `03-fabrics-and-materials §3.3 GSM`) |
| Docker stack | `cd avatar-ui && docker compose ps` | `ui`, `server`, `mcp` running/healthy |
| UI | open `http://localhost:8090` (or `:5173` dev) | avatar loads; ask a question, get a grounded answer |
| MCP | `python mcp_server/examples/python_client.py` (env: `EDNA_MCP_URL`, `EDNA_MCP_TOKEN`) | 6 tools listed; `edna_health` shows `supabase_configured: true` |
| Ingestion | `python ingestion/ingest.py --dry-run` (or MCP `ingestion_status`) | lists PENDING files, no 401s |

## 8. Start/stop scripts

Repo-root convenience wrappers around Docker Compose (Docker path, §5):

| Script | What | Flags |
|--------|------|-------|
| `./start-edna.sh` | prechecks (docker, daemon, `avatar-ui/.env` — auto-creates from `.env.example` and stops for you to edit), `docker compose up -d --build`, waits for health, prints URLs | `--skip-build` reuse images · `--pull` `git pull --ff-only` first · `-h` |
| `./stop-edna.sh` | `docker compose down` from `avatar-ui/` | `--volumes` also delete volumes (**slow**: model cache re-downloads) · `-h` |

Both are idempotent and runnable from any working directory. Native runs
(§6) have no single start/stop — stop each terminal process with Ctrl+C.

## 9. Tests

```bash
python tests/test_mcp_server.py        # stdlib-only unit tests (transport exercised via examples)
python tests/test_avatar_server.py     # stdlib-only unit tests
python tests/test_ingestion.py         # stdlib-only unit tests
cd avatar-ui && npm test               # vitest (rig + UI logic)
cd avatar-ui && npm run typecheck      # tsc, core + app
cd avatar-ui && npm run check:offline  # offline/PWA asset check
```

## 10. Day-2 operations (pointer)

Rebuild one service, follow logs, restart `mcp` after token rotation, reload
the corpus, rotate `EDNA_MCP_TOKEN`, unregister the service worker after UI
changes — see [DEPLOY.md](DEPLOY.md) §Day-2/troubleshooting. Quick hits:

```bash
cd avatar-ui
docker compose logs -f server                 # brain logs
docker compose up -d --build ui               # rebuild frontend only
docker compose restart mcp                    # after .env token change
```

## 11. Troubleshooting

| Symptom | Cause / fix |
|---------|-------------|
| `port is already allocated` | port taken on host → change `AVATAR_UI_PORT` / `EDNA_MCP_PORT` in `avatar-ui/.env` |
| MCP calls return 401 | token mismatch — `EDNA_MCP_TOKEN` must match in Edna's `.env` and the client |
| `supabase_configured: false` | `SUPABASE_DB_URL` missing/wrong in `avatar-ui/.env` |
| Answers say corpus doesn't cover it | corpus not loaded → §5/§6.1 load step; check documents count (§7) |
| UI change not visible | service worker cache → unregister SW / hard-refresh; rebuild `ui` |
| First build very slow | normal — downloads base images + wheels once; cache makes rebuilds fast |
| Native: brain + MCP both on 8766 | brain audio twin defaults to `EDNA_AUDIO_PORT=8766` → set the brain's to `8767` when MCP HTTP runs locally too |
| Ingestion finds no files / moves fail | check `CORPUS_HOST_DIR` mount + that files are in `PENDING FILES FOR CORPUS` (see `ingestion/README.md`) |
| `inserted 0 chunks` warning | documents table empty → run `load_documents.py` before `load_chunks.py` |

## 12. Repository layout

```
garment-knowledge/{en,te}/   seed corpus documents (10 + 10)
rag/                         load → chunk → embed → index; agent.py brain CLI
ingestion/                   Drive PENDING→COMPLETED/FAILED pipeline (job)
avatar-ui/
  src/                       React/Vite frontend (3D avatar, chat UI)
  server/                    Python WebSocket brain (port 8765)
  tools/                     make-sw.mjs (build), offline check, rig tools
  docker-compose.yml         ui (8090) · server (8765) · mcp (8766) · hf-cache
mcp_server/                  MCP server + CLIENT_GUIDE + examples/
tests/                       stdlib unit tests (mcp, avatar server, ingestion)
BUILD_AND_RUN.md             this file
DEPLOY.md                    production Docker runbook + day-2 ops
start-edna.sh / stop-edna.sh whole-stack start/stop (Docker)
```
