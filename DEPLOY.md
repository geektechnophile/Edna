# Edna — Build & Deploy (Backend + Frontend) in One Go

Everything runs from `avatar-ui/docker-compose.yml`:

| Service | What | Published port |
|---|---|---|
| `ui` | React frontend, built and served by nginx (proxies `/avatar-ws`) | `8090` (`AVATAR_UI_PORT`) |
| `server` | Python brain: WebSocket server → `rag/agent.py` (BGE-M3 + Supabase pgvector + Ollama) | internal only (8765, debug: uncomment `ports:` in compose) |
| `mcp` | MCP server for other agents (`mcp_server/`) | `8766` (`EDNA_MCP_PORT`) |

Staying **on the host** (not containers): **Ollama** (LLM) and **Supabase**
(database) — containers reach them via `host.docker.internal`. HuggingFace
models (BGE-M3, CLIP) download into the persistent `hf-cache` volume.

**Shortcut:** from the repo root, `./start-edna.sh` builds + starts everything
and `./stop-edna.sh` stops it. Full component map (Docker + native, incl. the
RAG/ingestion jobs and tests): [BUILD_AND_RUN.md](BUILD_AND_RUN.md).

## Prerequisites (host)

- Docker Engine + Compose v2 — check: `docker --version && docker compose version`
- Git
- ~10 GB free disk (first build: CPU torch + HF models)
- Internet access on first run (pip/npm/model downloads)

## Step 0 — Get the code

```bash
git clone https://github.com/geektechnophile/Edna.git
cd Edna
```

## Step 1 — Start Ollama + pull models (host)

```bash
ollama serve                              # if not already running as a service
ollama pull qwen2.5:7b-instruct           # main chat model (matches .env default)
ollama pull llava                         # optional: image analysis (~4.7 GB)
                                          # …or set EDNA_VISION_MODEL=off in .env
curl -s http://localhost:11434/api/tags   # verify Ollama is up
```

## Step 2 — Prepare the database (Supabase)

Pick one:

**A. Cloud Supabase (fastest):** create a project at supabase.com →
SQL Editor → paste **`rag/schema.sql`** → Run. Then use the *Session pooler*
connection string (Dashboard → Settings → Database) in `.env` (Step 3).

**B. Local Supabase CLI:** full procedure in `rag/README.md`
(`supabase init && supabase start` in its own folder, apply `rag/schema.sql`
via `psql "$SUPABASE_DB_URL" -f rag/schema.sql` or the SQL editor at
`http://localhost:54323`). The default `.env.example` URL already targets
the local CLI (port 54322).

## Step 3 — Configure `.env`

```bash
cd avatar-ui
cp .env.example .env
```

Edit `.env`:

- `SUPABASE_DB_URL` — local default (54322) or your cloud pooler string.
- `OLLAMA_MODEL` — model you pulled in Step 1.
- `EDNA_MCP_TOKEN` — **recommended:** a long random secret
  (`openssl rand -hex 32`); other agents must send it as
  `Authorization: Bearer <token>` to the MCP endpoint.
- `AVATAR_UI_PORT` / `EDNA_MCP_PORT` — change only if 8090/8766 are taken.
- Leave `EDNA_AVATAR_TOKEN` unset for local use (if you set it, it must
  match `"token"` in `avatar-ui/public/config.json`).

## Step 4 — Build all images

```bash
docker compose build
```

Builds `ui` (node `npm ci && npm run build` → nginx) and the shared
brain image for `server` + `mcp` (CPU torch + rag + ingestion + MCP deps,
installed with **uv** + BuildKit cache mounts; contexts slimmed via
`.dockerignore`). First build is mostly wheel downloads (network-speed
dependent, minutes); rebuilds with unchanged requirements reuse the cache
and finish in seconds.

## Step 5 — Load the corpus into the database (one time)

Runs inside the `server` container (deps + `.env` already wired):

```bash
docker compose run --rm server bash -c "python rag/load_documents.py && python rag/chunker.py && python rag/embedder.py && python rag/load_chunks.py"
```

Expect `load_documents` to report `en=10, te=10`. The first `embedder.py`
run downloads BGE-M3 (~2 GB) into the `hf-cache` volume — subsequent runs
and restarts reuse it. (Host-only alternative: same four commands from
`rag/` with `pip install -r requirements.txt` and `SUPABASE_DB_URL`
exported — see `rag/README.md`.)

## Step 6 — Start everything

```bash
docker compose up -d
docker compose ps            # ui, server, mcp should come up (server/mcp healthy)
```

First start may take a few minutes: the brain downloads embedding/vision
models into `hf-cache` on first use. Watch with `docker compose logs -f server`.

## Step 7 — Verify

1. **Frontend:** open <http://localhost:8090> — wait for status **Ready**,
   ask e.g. *"Which GSM should I use for a hoodie and what does it cost?"*
   (Telugu works too). First answers are slow on CPU — that's normal.
2. **Backend:** `docker compose logs -f server` shows connections and
   retrieval logs (`[retrieval] lang=… chunks=…`).
3. **MCP:** `docker compose logs mcp` prints the endpoint line. From
   another agent/machine: connect MCP client to
   `http://<host>:8766/mcp` with header `Authorization: Bearer <EDNA_MCP_TOKEN>`
   (client snippets in `mcp_server/README.md`). Quick check:
   `edna_health` tool should report `supabase_configured: true`.

Done — frontend :8090, brain internal, MCP :8766.

## Day-2 operations

```bash
cd avatar-ui
git pull && docker compose up -d --build     # redeploy after code changes
docker compose logs -f [ui|server|mcp]       # follow logs
docker compose down                          # stop (models in hf-cache survive)
docker compose down -v                       # stop + wipe hf-cache (slow next start)
docker compose build --no-cache && docker compose up -d   # full clean rebuild
```

**After any frontend change**, the browser may keep serving the old build
from the service-worker cache: hard-refresh (Ctrl+Shift+R) or DevTools →
Application → Service workers → **Unregister**, then reload.

**Corpus refresh** (after editing `garment-knowledge/` docs or adding corpus
files): re-run Step 5 (`load_documents` only needed for new/renamed docs;
day-to-day: `chunker.py && embedder.py && load_chunks.py`).

**Corpus ingestion (optional):** drop files into `PENDING FILES FOR CORPUS`
under your corpus root (`D:\CORPUS` on Windows — set `CORPUS_HOST_DIR` in
`avatar-ui/.env`, mounted at `/corpus` in the containers), then run a pass
via the MCP `ingest_drive_pending` tool or `python ingestion/ingest.py`
(`--dry-run` to preview). Files move to COMPLETED/FAILED FILES FOR CORPUS.
Legacy Google Drive mode: `--source drive` + credentials. See
`ingestion/README.md`.

## Troubleshooting quick hits

| Symptom | Fix |
|---|---|
| `port is already allocated` | Change `AVATAR_UI_PORT` / `EDNA_MCP_PORT` in `.env`, then `docker compose up -d` |
| Answers fail / Ollama errors in logs | `ollama serve` running? Model pulled (Step 1)? On Windows/WSL Ollama may bind localhost only — start with `OLLAMA_HOST=0.0.0.0:11434 ollama serve` |
| Empty/weak answers | Corpus not loaded → re-run Step 5; check `[retrieval] chunks=` in server logs |
| UI loads but never "Ready" | `docker compose logs server` — usually DB/Ollama env wrong in `.env` |
| Old UI after redeploy | Service-worker cache — unregister SW + hard refresh (above) |
| MCP 401 | Send `Authorization: Bearer <EDNA_MCP_TOKEN>`; token matches `.env` |
| Very slow first start | Normal once (torch + BGE-M3/CLIP downloads into `hf-cache`) |

## Without Docker (dev alternative)

Two terminals — full details in `avatar-ui/README.md`:

```bash
# terminal 1 — brain (port 8765)
pip install -r avatar-ui/server/requirements.txt
SUPABASE_DB_URL='postgresql://postgres:postgres@127.0.0.1:54322/postgres' \
  python avatar-ui/server/edna_avatar_server.py

# terminal 2 — frontend
cd avatar-ui && npm install && npm run dev     # http://localhost:5173
```
