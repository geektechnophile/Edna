# Garment Industry Knowledge Corpus

A curated, citation-grounded knowledge base on **end-to-end garment development**,
designed so a locally deployed agentic AI can read, learn from, and answer accurately
about how a garment goes from a design idea to a finished, shipped product.

## What's here

| # | Document | Covers |
|---|----------|--------|
| 01 | Design Brief & Concept Development | Customer, use case, price point, moodboard, line planning |
| 02 | Tech Pack (Technical Package) | Flats, BOM, measurements, construction, labels, QC |
| 03 | Fabrics & Materials | Fibres, weaves/knits, GSM, selection, testing |
| 04 | Pattern Making & Grading | Blocks, seam allowance, notches, grading, markers |
| 05 | Sampling & Prototyping | Proto, fit, size-set, PP, TOP, shipment samples |
| 06 | Production | Cutting, sewing, finishing, line organisation |
| 07 | Quality Control & Testing | AQL, inspection stages, defect classes, tolerances |
| 08 | Costing & Pricing | Fabric/CMT/FOB, SMV, consumption, margins |

Each topic is available in **English** (`en/`) and **Telugu** (`te/`).

## How an agent should use this

1. **Chunk** each Markdown file by its `##` headings for retrieval (RAG).
2. **Embed** the chunks with a local embedding model and store them in a vector
   database (e.g. Supabase `pgvector`) for semantic search.
3. **Retrieve** the most relevant chunks for a user question, then answer using
   only those chunks and cite the document + section.
4. The `Sources` section at the end of each file lists the references the content
   was grounded in.

## Storage

These files are the source of truth. They are also published to:
- **Google Drive** — a folder `Garment Knowledge Corpus` (human-readable, shareable).
- **Supabase** — table `garment_knowledge_documents` (machine-readable, for RAG).

## Scope note

This is a **starter** corpus (8 core documents). It intentionally omits deeper
specialist topics — sustainability, PLM/supply-chain, sizing systems, printing &
embroidery, and compliance/labelling law — which can be added as a second tier.
