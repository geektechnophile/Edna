# Local Agentic RAG — Deployment Guide

Turns the `garment-knowledge/` corpus into a working, offline agent: ONE
enterprise fashion architect that answers fashion-design questions in English
or Telugu, grounded in the corpus with citations.

```
question → BGE-M3 embed → pgvector search (language-filtered, Supabase)
         → doc-09 persona prompt → local Ollama LLM → cited answer
```

## Prerequisites

| Need | Get it | Notes |
|---|---|---|
| Python 3.10+ | python.org | `python --version` |
| Ollama | https://ollama.com | runs the LLM locally |
| An LLM pulled | `ollama pull qwen2.5:7b-instruct` | best Telugu among small models; English-first alternative: `llama3.1:8b` |
| Supabase project | existing `meridian-poc` project works | hosts pgvector |
| ~2 GB disk + ~8 GB RAM | — | embedding model + LLM |

## Where should the database live? (cloud vs local Ubuntu)

**Option A — the existing cloud project (fastest, nothing to install on Ubuntu).**
The corpus is already in Supabase project `meridian-poc`. Just open the SQL
Editor in your browser:

```
https://supabase.com/dashboard/project/ypasdfsdwztlyymlpypt/sql
```

paste `rag/schema.sql`, Run. Or do it from the Ubuntu terminal:

```bash
sudo apt install -y postgresql-client
export CLOUD_DB="postgresql://postgres.ypasdfsdwztlyymlpypt:<PASSWORD>@aws-0-ap-south-1.pooler.supabase.com:5432/postgres"
psql "$CLOUD_DB" -f rag/schema.sql          # session-pooler URI: Supabase → Settings → Database
```

Then `SUPABASE_DB_URL="$CLOUD_DB"` everywhere below. The documents table is
already populated in the cloud — skip the mirroring step.

**Option B — a fully local Supabase on Ubuntu (everything offline).**
Docker + Supabase CLI; its Studio includes the SQL Editor at
`http://127.0.0.1:54323`:

```bash
# 1. Docker Engine (official convenience script)
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER            # then log out & back in

# 2. Supabase CLI (Linux binary from GitHub releases)
wget https://github.com/supabase/cli/releases/latest/download/supabase_linux_amd64.tar.gz
tar -xzf supabase_linux_amd64.tar.gz
sudo install supabase /usr/local/bin/supabase
supabase --version

# 3. create and start the local stack (~10 containers on first run)
mkdir ~/supabase-garment && cd ~/supabase-garment
supabase init
supabase start
```

`supabase start` prints the three URLs you need:

| Service | Local URL |
|---|---|
| **Studio (SQL Editor lives here)** | `http://127.0.0.1:54323` |
| API | `http://127.0.0.1:54321` |
| Postgres | `postgresql://postgres:postgres@127.0.0.1:54322/postgres` |

```bash
# 4. open the editor
xdg-open http://127.0.0.1:54323          # left sidebar → SQL Editor
#    …then paste rag/schema.sql and Run (or apply it from the terminal):
psql "postgresql://postgres:postgres@127.0.0.1:54322/postgres" -f rag/schema.sql

# 5. populate the documents table locally (offline — no cloud password needed)
export SUPABASE_DB_URL="postgresql://postgres:postgres@127.0.0.1:54322/postgres"
python load_documents.py          # → expect: en=10, te=10

#    (alternative: copy exactly from the cloud project, incl. drive_file_id:
#     psql "$CLOUD_DB" -c "\copy (SELECT slug,title,category,language,content,source_urls,drive_file_id FROM garment_knowledge_documents) TO 'documents.csv' CSV HEADER"
#     psql "$SUPABASE_DB_URL" -c "\copy garment_knowledge_documents(slug,title,category,language,content,source_urls,drive_file_id) FROM 'documents.csv' CSV HEADER")

# 6. point the RAG stack at the local DB (already exported above)

# later: stop / restart / reset
supabase stop            # frees Docker resources
supabase start           # Studio is back at 127.0.0.1:54323
supabase db reset        # wipes local data (re-apply schema.sql + mirror)
```

### WSL2 fix: `supabase start` fails with a port error

Seen on Windows + WSL2 + Docker Desktop:

```
failed to start docker container "supabase_analytics_…": ports are not available:
exposing port TCP 0.0.0.0:54327 -> 127.0.0.1:0: /forwards/expose returned unexpected status: 500
```

This is Docker Desktop's Windows-side port forwarder failing to bind the
analytics (Logflare) port 54327 — a Windows host issue, not a Supabase bug.
Fix in this order (step 2 solves most cases):

1. **Clean leftovers**, then retry once:
   ```bash
   cd ~/supabase-garment
   supabase stop
   docker ps -a --filter name=supabase --format "{{.Names}}  {{.Status}}"
   supabase start
   ```
2. **Reset the Windows NAT forwarder** — PowerShell **as Administrator** on
   Windows (this exact `/forwards/expose 500` is the classic stale-winnat
   symptom), or simply restart Docker Desktop:
   ```powershell
   net stop winnat
   net start winnat
   ```
   then `supabase start` again in Ubuntu.
3. **If 54327 is reserved on Windows, move it** — check reserved ranges:
   ```powershell
   netsh interface ipv4 show excludedportrange protocol=tcp
   ```
   If 54327 falls inside a listed range, edit
   `~/supabase-garment/supabase/config.jsonc`, and in the `"analytics"` block
   change `"api_port": 54327` to e.g. `55327` (older CLI versions: the same
   key under `[analytics]` in `supabase/config.toml`), then `supabase start`.
   Studio (54323), API (54321) and Postgres (54322) are unaffected.

Verify with `supabase status` — Studio must answer at
`http://127.0.0.1:54323` (open it in the Windows browser; WSL2 forwards
localhost by default).

## Step 1 — one-time database setup

Run `rag/schema.sql` in the **Supabase SQL Editor** (paste → Run) — cloud:
`https://supabase.com/dashboard/project/ypasdfsdwztlyymlpypt/sql`, local:
`http://127.0.0.1:54323` — or from a terminal: `psql "$SUPABASE_DB_URL" -f rag/schema.sql`.
It creates the `garment_knowledge_documents` table (if missing — a fresh local
install needs it) and the `garment_knowledge_chunks` table (1024-dim pgvector),
language/document indexes, and trigram indexes for keyword fallback. It is
idempotent — safe to re-run on either install.

## Step 2 — install Python dependencies

```bash
cd rag
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Step 3 — chunk the corpus

```bash
python chunker.py
```

Reads every `garment-knowledge/en/*.md` + `te/*.md`, splits on `##` headings
(tables stay atomic, the Sources section becomes metadata instead of vector
noise) and writes `chunks.jsonl`. Expect **~184 chunks (92 EN + 92 TE)**.

Single document: `python chunker.py --slug 03-fabrics-and-materials`

## Step 4 — embed

```bash
python embedder.py
```

Downloads **BAAI/bge-m3** (~2 GB, 1024-dim, multilingual — Telugu included) on
the first run; afterwards fully offline. Writes `embeddings.jsonl`.

## Step 5 — load into Supabase

Get the connection string: **Supabase → Project Settings → Database →
Connection string → Session pooler** (port 5432), then:

```bash
export SUPABASE_DB_URL="postgresql://postgres.<project-ref>:<PASSWORD>@aws-0-ap-south-1.pooler.supabase.com:5432/postgres"
python load_chunks.py
```

Default reloads ALL chunks (simplest consistency model); one document:
`python load_chunks.py --slug 03-fabrics-and-materials`

Verify: the script prints per-language counts (expect `en=92, te=92`).

## Step 6 — run the agent

```bash
ollama serve                          # or keep the desktop app running
python agent.py "Which GSM should I use for a hoodie and what does it cost?"
python agent.py "హుడీకి ఏ GSM వాడాలి మరియు ఖర్చు ఎంత?"    # auto-detects Telugu
python agent.py --lang te "Which GSM for a hoodie?"       # force the language
python agent.py -k 8 "AQL plan for a knit polo"           # retrieve more chunks
```

The agent:
- announces the active role (designer, pattern maker, QA, costing…) per doc 09
- cites `(doc <slug> §<section>)` for claims and lists retrieved sections
- refuses to fabricate numbers/standards missing from the corpus
- widens retrieval to the other language when similarity is weak, then falls
  back to trigram keyword search before saying "not in the corpus"

Optional env vars: `OLLAMA_MODEL` (default `qwen2.5:7b-instruct`),
`OLLAMA_HOST` (default `http://localhost:11434`).

## Re-sync after editing the corpus

1. Edit the markdown in `garment-knowledge/`
2. `python chunker.py` → `python embedder.py`
3. `python load_documents.py` (refresh document rows) → `python load_chunks.py --slug <changed-slug>` (or no flag for a full reload)
4. Commit + push the repo, then mirror the change to Drive + Supabase
   (`garment_knowledge_documents`) per `garment-knowledge/RAG-INTEGRATION-NOTES.md` §6

## Troubleshooting

| Symptom | Fix |
|---|---|
| `chunks table now: (total 0)` | `schema.sql` not run, or `SUPABASE_DB_URL` points to another project |
| `inserted 0 chunks` + WARNING about missing documents rows | documents table empty — run `python load_documents.py` before `load_chunks.py` |
| `server closed the connection unexpectedly` on 127.0.0.1:54322 | the db container is unhealthy/restarting (often after an aborted first start). Check: `docker ps -a --filter name=supabase_db --format "{{.Names}}  {{.Status}}"`; recreate: `supabase stop && docker rm -f $(docker ps -aq --filter name=supabase) && supabase start`; still crashing → `docker logs supabase_db_supabase-garment --tail 50` |
| `ERROR: This version requires zstd for extraction` (ollama install) | `sudo apt-get install -y zstd`, then rerun the install script |
| `Command 'ollama' not found` but agent.py can't reach it | service didn't start (WSL without systemd — the installer prints `WARNING: systemd is not running`): start it with `nohup ollama serve > ~/ollama.log 2>&1 &`; permanent fix: enable systemd (`/etc/wsl.conf` → `[boot]` → `systemd=true`, then `wsl.exe --shutdown` from Windows) so the installed service auto-starts |
| connection times out | use the **Session pooler** URI (port 5432), not the direct IPv6 one |
| first embed run is slow / fails offline | it needs internet once for the model download; after that it is offline |
| Telugu answers come out in English | use `qwen2.5:7b-instruct` (better Telugu) or raise to `qwen2.5:14b` if RAM allows |
| answers hallucinate | lower temperature is already 0.2; check retrieval printed sections actually relate to the question; increase `-k` |

## Files

| File | Role |
|---|---|
| `schema.sql` | pgvector target table + indexes (run once) |
| `chunker.py` | corpus → `chunks.jsonl` (no dependencies) |
| `embedder.py` | `chunks.jsonl` → `embeddings.jsonl` (BGE-M3) |
| `load_documents.py` | corpus → `garment_knowledge_documents` rows (offline local setup) |
| `load_chunks.py` | load + upsert into Supabase pgvector |
| `agent.py` | retrieve → doc-09 persona → Ollama answer |
