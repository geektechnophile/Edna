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

-- ── visual ingestion layer ───────────────────────────────────────────
-- Mirrors the meridian-poc migration corpus_visual_ingestion_layer.
-- Every image/diagram extracted from a source file gets one row here;
-- OCR word blocks get one row each in the companion table. Re-running
-- this file on a database created before the visual layer adds the
-- registry columns and creates the tables (all idempotent).

create extension if not exists pg_trgm;

-- registry visual summary columns (no-op on databases created from the
-- current schema above, which already includes them)
alter table corpus_ingestion_registry
  add column if not exists visual_count int not null default 0;
alter table corpus_ingestion_registry
  add column if not exists visual_embedded boolean not null default false;
alter table corpus_ingestion_registry
  add column if not exists ocr_status text not null default 'not_run';
alter table corpus_ingestion_registry
  add column if not exists geometry_status text not null default 'not_run';
alter table corpus_ingestion_registry
  add column if not exists validation_status text not null default 'not_run';

create table if not exists garment_knowledge_visual_assets (
  id uuid primary key default gen_random_uuid(),
  document_id uuid references garment_knowledge_documents(id) on delete cascade,
  source_sha256 text not null,          -- SHA-256 of the source file
  asset_sha256 text not null,           -- SHA-256 of the extracted asset bytes
  ordinal int not null,                 -- stable position within the source file
  source_kind text not null              -- embedded_image|page_render|standalone_image|vector_file
    check (source_kind in ('embedded_image', 'page_render',
                           'standalone_image', 'vector_file')),
  source_filename text,                 -- original filename inside the source (EPUB/DOCX media, standalone)
  page_number int,                      -- 1-based page for PDF page renders / embedded images
  locator text,                         -- staging path inside the source archive, xref, etc.
  mime_type text,
  width_px int,
  height_px int,
  byte_size bigint,
  storage_path text,                    -- local binary artifact (ingestion/out/visuals/<sha12>/…)
  ocr_status text not null default 'pending',  -- pending|done|skipped|failed
  ocr_text text,
  ocr_confidence numeric,
  caption text,
  caption_source text,                  -- e.g. 'ollama:<model>'; NULL when no VLM caption
  embedding_model text,                 -- e.g. 'openai/clip-vit-base-patch32'
  embedding vector(512),                -- CLIP image embedding; NULL when vision embed unavailable
  geometry jsonb not null default '{}', -- vector primitives (SVG/DXF): coords, lengths, angles, notches…
  metrics jsonb not null default '{}',  -- measured summaries (counts, areas, perimeter…)
  validation_status text not null default 'not_run',  -- pass|warn|fail|not_run
  validation_report jsonb not null default '[]',
  metadata jsonb not null default '{}',
  created_at timestamptz default now(),
  updated_at timestamptz default now(),
  unique (source_sha256, ordinal)
);
create index if not exists idx_gkva_document
  on garment_knowledge_visual_assets (document_id);
create index if not exists idx_gkva_source_sha
  on garment_knowledge_visual_assets (source_sha256);
create index if not exists idx_gkva_validation
  on garment_knowledge_visual_assets (validation_status);
create index if not exists idx_gkva_embedding_hnsw
  on garment_knowledge_visual_assets using hnsw (embedding vector_cosine_ops);
create index if not exists idx_gkva_ocr_trgm
  on garment_knowledge_visual_assets using gin (ocr_text gin_trgm_ops);
create index if not exists idx_gkva_caption_trgm
  on garment_knowledge_visual_assets using gin (caption gin_trgm_ops);
create index if not exists idx_gkva_geometry_gin
  on garment_knowledge_visual_assets using gin (geometry);
create index if not exists idx_gkva_metadata_gin
  on garment_knowledge_visual_assets using gin (metadata);

create table if not exists garment_knowledge_visual_ocr_blocks (
  id uuid primary key default gen_random_uuid(),
  asset_id uuid references garment_knowledge_visual_assets(id) on delete cascade,
  block_no int not null,
  text text not null,
  confidence numeric,
  bbox jsonb,                           -- {x0,y0,x1,y1} in image pixels
  unique (asset_id, block_no)
);
create index if not exists idx_gkvob_asset
  on garment_knowledge_visual_ocr_blocks (asset_id);
create index if not exists idx_gkvob_text_trgm
  on garment_knowledge_visual_ocr_blocks using gin (text gin_trgm_ops);

alter table garment_knowledge_visual_assets enable row level security;
alter table garment_knowledge_visual_ocr_blocks enable row level security;
