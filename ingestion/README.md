# Corpus ingestion pipeline

Automated, incremental ingestion of new source files into the Garment
Knowledge Corpus. It watches the Google Drive folder
**`/PENDING FILES FOR CORPUS`** (id `1fU4SWfgfGgAAXm_o04mkZr-4strzWKFC`),
and for every new file: hashes it (SHA-256), extracts structured garment
knowledge, validates, chunks + embeds + indexes it into the corpus store,
and only then moves the original into **`/COMPLETED FILES FOR CORPUS`**
(id `19zBcbMJhNH9iH16Anjvwr6L5ozgoN6TV`). Failures land in
**`/FAILED FILES FOR CORPUS`** (id `17_2ARea4uVnaIBw98WQA4MKWbYiIZerH`)
with a `<filename>.error.log` beside them. Re-running is always safe.

## Formats

PDF, EPUB, SVG, DXF, JSON, YAML, CSV, TXT, MD, DOCX, images
(stdlib-first parsers; `pypdf`/`PyYAML`/`Pillow` used when installed —
see `requirements.txt`). Images are indexed as metadata records (no OCR).
Image-only scanned PDFs fail validation and route to FAILED with a log
saying OCR is required.

## Structured extraction

`extract.py` pulls the fact kinds this corpus needs — **pattern geometry**
(notch, grain line, dart, seam allowance…), **measurement ratios/specs**,
**ease formulas**, **stitch pairs** (stitch types, SPI), **fabric
specifications** (GSM, composition, width…), **construction notes** — into
a leading "Structured facts" section so they are retrievable, detects
EN/TE, and guesses the existing corpus category.

## Registry & resume semantics

State per distinct SHA-256 lives in SQLite (`registry.sqlite3`, source of
truth for skip/resume) and mirrors to Supabase
`corpus_ingestion_registry` when `SUPABASE_DB_URL` is set:

```
discovered → downloaded → extracted → validated → indexed → completed
any stage ──error──► failed (attempts+1, error kept)
```

- Hash already `indexed`/`completed` → **duplicate**: ingest skipped,
  file just moved to COMPLETED.
- Crash after indexing but before the move → next run sees `indexed`
  and only performs the move. No double-indexing.
- Name conflict in the destination → timestamped suffix
  (`name-20261229T120000Z.ext`), original name otherwise preserved.
- `--requeue-failed` moves FAILED files back to PENDING and resets
  their registry rows for another attempt.

## Indexing

Chunks follow the existing `rag/` conventions (≤~2,400 chars, tables
atomic, `[doc: … | section: … | lang: …]` prefix) and embed with
**BAAI/bge-m3** (1024-dim) into `garment_knowledge_chunks`. Without
`SUPABASE_DB_URL` (or psycopg2) chunks are written to
`ingestion/out/<slug>.chunks.jsonl` instead. If the embedding model
cannot be loaded, chunks are stored with NULL embeddings and the run
logs a loud WARNING; add `--require-embeddings` to route such files to
FAILED instead of completing them.

Embedding runs on **CPU by default** (`CORPUS_EMBED_DEVICE=cpu`,
`CORPUS_EMBED_BATCH_SIZE=4`) because BGE-M3 can OOM on small GPUs when other
local apps hold VRAM. On a free GPU you can opt in with
`CORPUS_EMBED_DEVICE=cuda CORPUS_EMBED_BATCH_SIZE=2`; an out-of-memory error
is retried once with `batch_size=1` (on CPU if needed).

## Run it

```bash
export GOOGLE_DRIVE_ACCESS_TOKEN=$(gcloud auth print-access-token)  # or GOOGLE_APPLICATION_CREDENTIALS=/path/service-account.json (shared onto the folders)
export SUPABASE_DB_URL=postgresql://postgres.<ref>:<pwd>@aws-0-…pooler.supabase.com:5432/postgres
cd ingestion
pip install -r requirements.txt

python ingest.py --dry-run     # list PENDING, change nothing
python ingest.py               # one pass
python ingest.py --watch --interval 30 --verbose   # continuous, DEBUG logs
python ingest.py --requeue-failed
```

Local-directory mode (identical semantics, filesystem moves) — useful
for testing or pre-staged files:

```bash
python ingest.py --local-root ./corpus-root   # corpus-root/{pending,completed,failed}
```

Logs: console + `ingestion/logs/ingest.log` (INFO/DEBUG/ERROR per file).
Tests: `python ../tests/test_ingestion.py` (14 tests, stdlib-only OK).

Current PENDING contents at build time: two EPUBs of *Metric Pattern
Cutting for Menswear* and the Aldrich *Metric Pattern Cutting for
Women's Wear* PDF — they will be ingested on the first credentialed run.
