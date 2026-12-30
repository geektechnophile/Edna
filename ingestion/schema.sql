-- ingestion/schema.sql — Supabase side of the corpus ingestion pipeline.
-- Mirrors rag/schema.sql (documents + pgvector chunks) and adds the
-- SHA-256 processing registry. Idempotent; already applied to the
-- meridian-poc project (migration corpus_ingestion_registry_and_chunks).
--
-- Run on a fresh project: psql "$SUPABASE_DB_URL" -f ingestion/schema.sql
-- (rag/schema.sql creates garment_knowledge_documents; re-run both is safe.)

create extension if not exists vector;
create extension if not exists pgcrypto;

-- documents layer (same as rag/schema.sql)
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

-- chunk layer (pgvector, BAAI/bge-m3 = 1024 dims)
create table if not exists garment_knowledge_chunks (
  id uuid primary key default gen_random_uuid(),
  document_id uuid references garment_knowledge_documents(id) on delete cascade,
  lang text not null,
  category text not null,
  heading text,
  ordinal int not null,
  content text not null,
  embedding vector(1024),
  unique (document_id, ordinal)
);
create index if not exists idx_gkc_lang on garment_knowledge_chunks (lang);
create index if not exists idx_gkc_document on garment_knowledge_chunks (document_id);
create index if not exists idx_gkc_content_trgm
  on garment_knowledge_chunks using gin (content gin_trgm_ops);

-- ingestion registry: one row per distinct SHA-256 ever seen
create table if not exists corpus_ingestion_registry (
  id uuid primary key default gen_random_uuid(),
  sha256 text not null unique,
  drive_file_id text,
  filename text not null,
  mime_type text,
  size_bytes bigint,
  status text not null default 'discovered',  -- discovered|downloaded|extracted|validated|indexed|completed|failed
  attempts int not null default 0,
  error text,
  slug text,
  chunks int not null default 0,
  embedded boolean not null default false,
  visual_count int not null default 0,
  visual_embedded boolean not null default false,
  ocr_status text not null default 'not_run',
  geometry_status text not null default 'not_run',
  validation_status text not null default 'not_run',
  created_at timestamptz default now(),
  updated_at timestamptz default now(),
  completed_at timestamptz
);
create index if not exists idx_cir_sha256 on corpus_ingestion_registry (sha256);
create index if not exists idx_cir_status on corpus_ingestion_registry (status);

alter table garment_knowledge_documents enable row level security;
alter table garment_knowledge_chunks enable row level security;
alter table corpus_ingestion_registry enable row level security;
