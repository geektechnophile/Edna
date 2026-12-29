-- rag/schema.sql — full schema for the RAG layer, self-contained.
-- Works on the cloud Supabase project AND a fresh local Supabase
-- (`supabase start` → Studio SQL Editor, or: psql -f rag/schema.sql).
-- Idempotent — safe to re-run.

-- ── documents layer ──────────────────────────────────────────────
-- (skipped on the cloud project, where the table already exists)
create table if not exists garment_knowledge_documents (
  id uuid primary key default gen_random_uuid(),
  slug text not null,
  title text not null,
  category text not null,
  language text not null,
  content text not null,
  source_urls text,
  drive_file_id text,
  created_at timestamptz default now(),
  updated_at timestamptz default now(),
  constraint garment_knowledge_documents_language_check
    check (language in ('en','te'))
);
create index if not exists idx_gkd_category on garment_knowledge_documents (category);
create index if not exists idx_gkd_language on garment_knowledge_documents (language);
create index if not exists idx_gkd_slug     on garment_knowledge_documents (slug);

-- keyword fallback search on document bodies
create extension if not exists pg_trgm;
create index if not exists idx_gkd_content_trgm
  on garment_knowledge_documents using gin (content gin_trgm_ops);

-- ── chunk layer (pgvector) ───────────────────────────────────────
create extension if not exists vector;
create extension if not exists pgcrypto;   -- gen_random_uuid on older Postgres

create table if not exists garment_knowledge_chunks (
  id uuid primary key default gen_random_uuid(),
  document_id uuid references garment_knowledge_documents(id) on delete cascade,
  lang text not null,
  category text not null,
  heading text,                -- section title from the ## line
  ordinal int not null,        -- chunk order within the doc
  content text not null,
  embedding vector(1024),      -- BAAI/bge-m3 dense dimension
  unique (document_id, ordinal)
);

-- fast filtered vector search (language)
create index if not exists idx_gkc_lang
  on garment_knowledge_chunks (lang);

-- delete-per-doc reloads (load_chunks.py)
create index if not exists idx_gkc_document
  on garment_knowledge_chunks (document_id);

-- keyword fallback search on chunk text
create index if not exists idx_gkc_content_trgm
  on garment_knowledge_chunks using gin (content gin_trgm_ops);

-- ── access posture: parity with the cloud project ────────────────
-- RLS on, no public policies; the agent connects as the postgres
-- superuser (SUPABASE_DB_URL), which bypasses RLS.
alter table garment_knowledge_documents enable row level security;
alter table garment_knowledge_chunks    enable row level security;
