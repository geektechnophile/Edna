# Local Agentic AI — RAG Integration Notes

How to run a local, agentic RAG stack on top of this corpus. The corpus
(already in Google Drive + Supabase) is the knowledge layer; this file is the
operating guide for the AI that reads it.

## 0. Agent persona — Enterprise Fashion Solution Architect

The agent must **act as a professional enterprise architect/designer** with
end-to-end fashion design solution knowledge. Doc `09-enterprise-solution-architect`
(en + te) is the persona's operating playbook and should be the **first chunk
loaded into every conversation** (or pinned as the system prompt), before any
stage-specific retrieval.

- Role: ONE architect that has mastered every fashion role — designer, technical
  designer, textile technologist, pattern maker/grader, fit technician, sample
  coordinator, merchandiser, sourcing manager, production manager, quality manager,
  costing analyst, 3D digital product specialist, compliance officer — and can step
  into any of them on demand (doc 09 §9.1 role matrix).
- Retrieval rule: always include doc 09 §9.3 (stage map) context; retrieve
  stage docs 01–08 per question; quote formulas with their worked examples.
- Answer format: stage & doc reference → constraints → options table with
  cost/lead-time/quality-risk → recommendation → next actions with owners →
  citations (doc/section + `source_urls`).
- Language: mirror the user (en/te); metric units first; no fabricated numbers.

## 1. What was delivered

| Artifact | Location |
|---|---|
| Corpus source files (EN + TE, 20 docs incl. persona playbook + index) | `garment-knowledge/` in this repo |
| Runtime scripts (chunker → embedder → pgvector loader → agent) | `rag/` in this repo — see `rag/README.md` |
| Google Drive folder "Garment Knowledge Corpus" | https://drive.google.com/drive/folders/1hRIZq5UQo4OnT84WlQ5bwbqrznvvhgTG |
| Supabase table | `garment_knowledge_documents` in project `ypasdfsdwztlyymlpypt` (`meridian-poc`, ap-south-1) |

## 2. Supabase schema (already created)

```sql
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE garment_knowledge_documents (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  slug text NOT NULL,          -- '01-design-brief-and-concept' … '08-costing-and-pricing'
  title text NOT NULL,         -- English or Telugu title
  category text NOT NULL,      -- design|technical|materials|pattern|sampling|production|quality|costing
  language text NOT NULL,      -- 'en' | 'te'
  content text NOT NULL,       -- full markdown document body
  source_urls text,            -- ' | '-separated citation URLs
  drive_file_id text,          -- matching Google Drive file id (EN rows only)
  created_at timestamptz DEFAULT now(),
  updated_at timestamptz DEFAULT now()
);
-- indexes on category, language, slug; RLS enabled (no public policies —
-- access is service-role / owner-only by default)
```

Row count: **10 English + 10 Telugu = 20 rows.**

## 3. Chunking strategy (for pgvector or any local vector store)

Each document is structured so `##` headings are natural chunk boundaries:

1. Split on `## `. Keep the `# ` title line with the first chunk.
2. Chunk length target: ~300–700 tokens. Sections in these docs mostly fall
   inside that band; tables (GSM, AQL sample sizes) must stay inside one chunk.
3. Prepend context to every chunk before embedding:
   `[doc: 02-tech-pack | section: 2.5 Measurements, POM and tolerances | lang: en]`
   — the local agent can then cite "Tech pack §2.5" verbatim.
4. Embed both `content` and the generated `source_urls` string alongside; keep
   `slug`, `language`, `category` as metadata filters.

Example pgvector target table (run in Supabase if/when needed):

```sql
create extension if not exists vector;

create table garment_knowledge_chunks (
  id uuid primary key default gen_random_uuid(),
  document_id uuid references garment_knowledge_documents(id) on delete cascade,
  lang text not null,
  category text not null,
  heading text,                -- section title from the ## line
  ordinal int,                 -- section order within the doc
  content text not null,
  embedding vector(1024)       -- match your local embedding model dimension
);
```

Recommended local embedding models (all run offline): `bge-m3`
(multilingual — handles Telugu well, 1024-dim), `nomic-embed-text` via Ollama,
or `multilingual-e5-large` (1024-dim). BGE-M3 is the safest pick for EN+TE.

## 4. Query patterns the agent should use

- **Always filter on `language`** when the user's question language is known;
  answer in the user's language and cite from the same-language doc.
- **Cross-check cost formulas**: doc 08 has one formula per fact; the agent
  should quote the formula and the worked example together.
- **QC questions**: doc 07 owns AQL tables/defect classes; doc 02 §2.8 and
  doc 06 own tolerances and inspection timing — search all three for "inspect".
- **Sampling chain**: docs 05 (samples) ↔ 04 (grading before size-set) ↔ 07
  (inline QC). A question about "PP sample" should retrieve doc 05 §5.5 plus
  doc 06 §6.1 (delays caused by late PP approval).
- **GSM / fabric**: docs 03 (bands by garment) + 08 (fabric share of cost).
  Combine when the user asks "which GSM for a hoodie and what does it cost".

## 5. Local stack (suggested minimal setup)

```
Ollama (LLM: llama3.1-8b-instruct / qwen2.5-14b — qwen handles Telugu better)
  + BGE-M3 embeddings
  + pgvector in the existing Supabase Postgres (or a local Postgres mirror)
  + python client: supabase-py or psycopg → retrieve top-k=6 chunks
```

Flow for every answer:
1. Detect question language (en/te) → set metadata filter.
2. Embed question → vector search on `garment_knowledge_chunks` filtered by language.
3. If cosine similarity of the best chunk < ~0.35, widen to the other language
   (Telugu docs cover the identical content) before saying "not in corpus".
4. Compose the answer **with citations**: the corpus carries `source_urls`;
   the agent should attach the matching URL(s) and the doc slug/section.

## 6. Keeping the two stores in sync

- Supabase `drive_file_id` maps every row to its Drive file — all EN + TE rows
  are populated.
- Update protocol: edit in `garment-knowledge/` → re-upload to Drive → re-run
  the same INSERT/UPDATE into Supabase → re-embed changed chunks only
  (match on `slug` + `language`).
- `updated_at` exists on both sides of the pipeline for last-write detection.

## 7. Known follow-ups

1. ~~Finish Drive uploads~~ Done — all 20 corpus files are on Drive and every
   `garment_knowledge_documents` row has its `drive_file_id`.
2. ~~Confirm Telugu~~ Confirmed — the user accepted EN + TE delivery.
3. ~~Optional hardening~~ Done — `pg_trgm` GIN index on `content`
   (`idx_gkd_content_trgm`) and `CHECK (language IN ('en','te'))` are live.
4. ~~Build the runtime~~ Done — runnable stack in `rag/` (chunker, embedder,
   loader, Ollama agent); deployment steps in `rag/README.md`.
