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

## Step 1 — one-time database setup

Run `rag/schema.sql` in the **Supabase SQL Editor** (Database → SQL Editor →
paste → Run). It creates the `garment_knowledge_chunks` table (1024-dim
pgvector), language/document indexes, and a trigram index for keyword fallback.

> Idempotent — safe to re-run.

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
3. `python load_chunks.py --slug <changed-slug>` (or no flag for a full reload)
4. Commit + push the repo, then mirror the change to Drive + Supabase
   (`garment_knowledge_documents`) per `garment-knowledge/RAG-INTEGRATION-NOTES.md` §6

## Troubleshooting

| Symptom | Fix |
|---|---|
| `chunks table now: (total 0)` | `schema.sql` not run, or `SUPABASE_DB_URL` points to another project |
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
| `load_chunks.py` | load + upsert into Supabase pgvector |
| `agent.py` | retrieve → doc-09 persona → Ollama answer |
