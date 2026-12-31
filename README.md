# Edna — Garment Knowledge & Local Agentic RAG

A bilingual (English / Telugu), citation-grounded knowledge base on **end-to-end
garment development**, plus the offline-capable local RAG runtime that turns it into
an agent: **ONE enterprise fashion architect** that answers fashion-design questions
grounded in the corpus, with document/section citations.

```
garment-knowledge/ (EN + TE markdown)
        │  chunker.py → embedder.py → load_chunks.py
        ▼
Supabase Postgres + pgvector (documents + chunks)
        │  question → BAAI/bge-m3 embed → vector search (lang-filtered)
        ▼
doc-09 persona prompt → local Ollama LLM → cited answer in EN or TE
```

## Repository layout

| Path | What it holds |
|---|---|
| `garment-knowledge/en/` | 10 English topic documents, `01`–`10` |
| `garment-knowledge/te/` | The same 10 documents in Telugu |
| `garment-knowledge/README.md` | Corpus structure, agent persona prompt, storage and usage |
| `garment-knowledge/RAG-INTEGRATION-NOTES.md` | Persona operating playbook, Supabase schema, chunking/query patterns, sync protocol |
| `rag/` | Runnable local RAG stack: schema, chunker, embedder, loaders, agent |
| [rag/README.md](rag/README.md) | Full deployment guide (cloud or local Supabase, WSL2 fixes, troubleshooting) |
| `avatar-ui/` | Animated 3D avatar front end (from the JINX project) + the Python WebSocket server that answers it through `rag/agent.py` — the graphical alternative to the CLI agent |
| [avatar-ui/README.md](avatar-ui/README.md) | Avatar runbook: server + UI commands, voice notes, configuration |
| `ingestion/` | Incremental local-folder→corpus ingestion pipeline: watches `PENDING FILES FOR CORPUS` under the corpus root (`D:\CORPUS` on Windows), SHA-256 registry, structured garment extraction, visual ingestion (embedded images, OCR, CLIP embeddings, SVG/DXF geometry + validation), chunk/embed/index, atomic move to COMPLETED / FAILED with error logs |
| [ingestion/README.md](ingestion/README.md) | Pipeline usage, state machine, resume/retry semantics |
| `mcp_server/` | MCP server exposing Edna to other agents as tools (`ask_edna`, `search_corpus`, `analyze_image`, `ingest_drive_pending`, `ingestion_status`, `edna_health`) over stdio or streamable HTTP — see [mcp_server/README.md](mcp_server/README.md) |
| [DEPLOY.md](DEPLOY.md) | Complete build & deploy runbook (Docker): backend + frontend + MCP, corpus loading, verification, day-2 ops |
| [BUILD_AND_RUN.md](BUILD_AND_RUN.md) | Every component: build & run map (Docker or native), env reference, verification checklist — whole stack via `./start-edna.sh` / `./stop-edna.sh` (repo root) |

## Knowledge corpus

| # | Document | Covers |
|---|---|---|
| 01 | Design Brief & Concept Development | Customer, use case, price point, moodboard, line planning |
| 02 | Tech Pack (Technical Package) | Flats, BOM, measurements, construction, labels, QC |
| 03 | Fabrics & Materials | Fibres, weaves/knits, GSM, selection, testing |
| 04 | Pattern Making & Grading | Blocks, seam allowance, notches, grading, markers |
| 05 | Sampling & Prototyping | Proto, fit, size-set, PP, TOP, shipment samples |
| 06 | Production | Cutting, sewing, finishing, line organisation |
| 07 | Quality Control & Testing | AQL, inspection stages, defect classes, tolerances |
| 08 | Costing & Pricing | Fabric/CMT/FOB, SMV, consumption, margins |
| 09 | Enterprise Solution Architect | Persona & operating playbook: every fashion role, systems (PLM/3D/ERP), KPIs, decision frameworks, governance, risk |
| 10 | Fashion Design Process & Research | Trend research & forecasting, moodboards, croquis & technical flats, draping vs flat pattern, colour theory & Pantone |

Each file ends with a `Sources` section of reference URLs. These Markdown files are
the source of truth; they are also mirrored to a Google Drive folder
"Garment Knowledge Corpus" (human-readable, shareable) and Supabase table
`garment_knowledge_documents` (machine-readable, for RAG).

### Agent persona

Document `09-enterprise-solution-architect` is the persona's playbook and should be
loaded first in every conversation. The agent acts as one senior enterprise fashion
architect who has mastered every role — designer, technical designer, textile
technologist, pattern maker/grader, fit technician, sample coordinator,
merchandiser, sourcing manager, production manager, quality manager, costing
analyst, 3D digital product specialist, compliance officer — and steps into the
relevant role on demand, announcing it ("As your pattern maker: …"). Answers cite
`(doc <slug> §<section>)`, quote formulas with their worked examples, offer
cost/lead-time/quality trade-offs, state assumptions, name risks early, end with
next actions and owners, mirror the user's language (EN or TE, metric units first),
and never fabricate standards or numbers absent from the corpus. The full system
prompt is in [garment-knowledge/README.md](garment-knowledge/README.md).

## Quick start

Requires **Python 3.10+**, **Ollama** with a local LLM pulled, and a **Supabase
Postgres** project with `pgvector` and `pg_trgm` (cloud `meridian-poc` or a local
Supabase stack). See [rag/README.md](rag/README.md) for cloud vs. local setup,
including the WSL2 port fix.

```bash
# 1. Apply the schema (creates documents + chunks tables and indexes; idempotent)
psql "$SUPABASE_DB_URL" -f rag/schema.sql
#    or paste rag/schema.sql into the Supabase SQL Editor and Run

# 2. Install Python dependencies
cd rag
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt          # sentence-transformers, psycopg2-binary

# 3. Populate the documents table (local DB only; cloud project is already populated)
python load_documents.py                 # → en=10, te=10

# 4. Chunk, embed, and load the vector chunks
python chunker.py                        # → 184 chunks (92 EN + 92 TE)
python embedder.py                       # BAAI/bge-m3, 1024-dim (~2 GB first download)
python load_chunks.py                    # → en=92, te=92

# 5. Ask the agent
ollama serve
python agent.py "Which GSM should I use for a hoodie and what does it cost?"
python agent.py "హుడీకి ఏ GSM వాడాలి మరియు ఖర్చు ఎంత?"   # auto-detects Telugu
python agent.py --lang te "Which GSM for a hoodie?"       # force language
python agent.py -k 8 "AQL plan for a knit polo"           # retrieve more chunks
```

Prefer talking to the avatar over the terminal? The same agent
(`answer_question` in `rag/agent.py`) also backs the 3D avatar UI in
`avatar-ui/`: start the WebSocket server and the Vite dev server, then open
the page and type (or speak, in Chrome) your question:

```bash
SUPABASE_DB_URL=... python avatar-ui/server/edna_avatar_server.py   # ws://127.0.0.1:8765/avatar
cd avatar-ui && npm install && npm run dev                          # http://localhost:5173
```

See [avatar-ui/README.md](avatar-ui/README.md) for the full runbook.

Set `SUPABASE_DB_URL` to the **Session pooler** connection string (port 5432,
Supabase → Settings → Database → Connection string). Optional agent variables:
`OLLAMA_MODEL` (default `qwen2.5:7b-instruct`, best Telugu among small models;
English-first alternative `llama3.1:8b`) and `OLLAMA_HOST` (default
`http://localhost:11434`). Generated `chunks.jsonl` and `embeddings.jsonl` are
gitignored.

## How the RAG layer works

**Files in `rag/`:**

| File | Role |
|---|---|
| `schema.sql` | Idempotent schema: `garment_knowledge_documents`, `garment_knowledge_chunks` (1024-dim pgvector), language/document/trigram indexes, RLS enabled |
| `chunker.py` | Corpus → `chunks.jsonl` (stdlib only); `--slug` limits to one document |
| `embedder.py` | `chunks.jsonl` → `embeddings.jsonl` with `BAAI/bge-m3`, normalized 1024-dim vectors |
| `load_documents.py` | Corpus → `garment_knowledge_documents` rows (offline local setup); `--slug` supported |
| `load_chunks.py` | Replaces all chunks (or `--slug <slug>`) and inserts them with embeddings |
| `agent.py` | Language detection → retrieval → persona prompt → Ollama `/api/chat` → cited answer |

**Chunking:** splits on `## ` headings (preamble becomes `Overview`), targets
~2,400 chars per chunk with a 4,000-char hard cap, keeps markdown tables atomic,
excludes `Sources` / `మూలాలు` from vector text (URLs are kept as metadata), and
prefixes each chunk with `[doc: <slug> | section: <heading> | lang: <en|te>]`.
Current corpus: **184 chunks (92 EN + 92 TE)**.

**Retrieval:** embeds the question with the same BGE-M3 model and runs cosine
distance (`<=>`) search on `garment_knowledge_chunks`, filtered by detected
question language (Telugu Unicode block detection, overridable with `--lang`).
Top `k` defaults to 6. If the best similarity is below `0.35`, it widens to the
other language (the two corpora carry identical content) and then falls back to
`pg_trgm` keyword matching on chunk text before saying the answer is not in the
corpus. Both tables join on `document_id` to expose the document `slug`.

**Database & access:** both tables have row-level security enabled with no public
policies; the scripts connect as the Postgres owner via `SUPABASE_DB_URL`. The
`garment_knowledge_documents.drive_file_id` column maps rows to their Google Drive
files (all 20 rows populated in the cloud project).

**Re-sync after editing the corpus:** edit `garment-knowledge/` →
`python chunker.py` → `python embedder.py` → `python load_documents.py` →
`python load_chunks.py [--slug <changed-slug>]` → mirror the change to Drive +
Supabase and commit.

## Scope note

This is a **starter** corpus (10 core documents). It intentionally omits deeper
specialist topics — sustainability standards, sizing systems, printing &
embroidery, and compliance/labelling law — which can be added as a second tier.
For deployment options, troubleshooting, and the full query/sync playbook, see
[rag/README.md](rag/README.md) and
[garment-knowledge/RAG-INTEGRATION-NOTES.md](garment-knowledge/RAG-INTEGRATION-NOTES.md).
