-- rag/schema.sql — pgvector target table for the chunk layer.
-- Run ONCE in the Supabase SQL Editor (or any Postgres with pgvector).
-- Matches the DDL sketch in garment-knowledge/RAG-INTEGRATION-NOTES.md §3.

create extension if not exists vector;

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
create extension if not exists pg_trgm;
create index if not exists idx_gkc_content_trgm
  on garment_knowledge_chunks using gin (content gin_trgm_ops);
