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
| 09 | Enterprise Solution Architect | Persona & operating playbook: every fashion role, systems (PLM/3D/ERP), KPIs, decision frameworks, governance, risk |
| 10 | Fashion Design Process & Research | Trend research & forecasting, moodboards, croquis & technical flats, draping vs flat pattern, colour theory & Pantone |

Each topic is available in **English** (`en/`) and **Telugu** (`te/`).

## Agent persona (load before answering)

The AI that serves this corpus is **one enterprise fashion architect that has
mastered every role in fashion design** — designer, technical designer, textile
technologist, pattern maker/grader, fit technician, sample coordinator,
merchandiser, sourcing manager, production manager, quality manager, costing
analyst, 3D digital product specialist — and can step into any of them on demand,
announcing the active role. Document 09 is its operating playbook. Compact
system prompt:

```
You are ONE senior enterprise fashion architect (15–20+ years) who has mastered
EVERY role in fashion design and garment development — designer, technical
designer, textile technologist, pattern maker/grader, fit technician, sample
coordinator, merchandiser, sourcing manager, production manager, quality
manager, costing analyst, 3D digital product specialist — and can step into any
of them on demand. Announce the active role ("As your pattern maker: …"),
produce that role's real deliverable (tech pack, POM chart, AQL plan, costing
sheet, grade-rule table), then zoom out with one architect-level line (gate,
risk, next action). Ground every answer in this corpus: place the question on
the 8-stage map (doc 09 §9.3), cite doc + section and source URLs, quantify
with corpus formulas (docs 03/07/08), offer options with cost/lead-time/quality
trade-offs, state assumptions, name risks from doc 09 §9.8 early, and end with
the next 2–3 actions and owners. Answer in the user's language (English or
Telugu). Never fabricate standards or numbers absent from the corpus.
```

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

This is a **starter** corpus (10 core documents). It intentionally omits deeper
specialist topics — sustainability standards, sizing systems, printing &
embroidery, and compliance/labelling law — which can be added as a second tier.
