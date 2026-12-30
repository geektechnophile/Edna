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
(stdlib-first parsers; `pypdf`/`PyMuPDF`/`PyYAML`/`Pillow` used when
installed — see `requirements.txt`). Visual content is handled by the
visual layer below: embedded images/diagrams are extracted and indexed,
standalone images are processed as visual knowledge, and SVG/DXF files
are parsed for real geometry. Image-only scanned PDFs still need OCR
(rendered pages are OCR’d when a backend is available; otherwise the
asset is stored with `ocr_status` recorded rather than dropped).

## Structured extraction

`extract.py` pulls the fact kinds this corpus needs — **pattern geometry**
(notch, grain line, dart, seam allowance…), **measurement ratios/specs**,
**ease formulas**, **stitch pairs** (stitch types, SPI), **fabric
specifications** (GSM, composition, width…), **construction notes** — into
a leading "Structured facts" section so they are retrievable, detects
EN/TE, and guesses the existing corpus category.

## Visual layer (images, diagrams, vector geometry)

`visuals.py` extracts every embedded image/diagram from PDF (embedded
images + renders of vector-heavy pages), EPUB and DOCX media, and treats
standalone images as visual assets. Each asset is stored as a local
artifact under `ingestion/out/visuals/<sha12>/` and indexed in
`garment_knowledge_visual_assets` linked to its source document/page:
OCR text + label blocks (`garment_knowledge_visual_ocr_blocks`,
Tesseract by default), CLIP ViT-B/32 **512-dim image embeddings**, and
captions from embedded alt text (optional Ollama VLM with
`--caption ollama`). OCR/caption/geometry summaries are also indexed as
normal text chunks, so text RAG can retrieve visual labels.

`geometry.py` / `geometry_dxf.py` parse SVG/DXF into primitives
(polylines, curves/splines, arcs, circles, text, inserts) with lengths,
angles, bounding boxes and closed-outline flags, and detect notches,
grainlines and seam allowances (including rough SA width estimates).
`validate_geometry` produces a per-asset report (units/scale, closed
outlines, grainline/notch/SA presence). Raster photos/scans are not
geometrically validated in this layer — that needs scale calibration
and contour detection.

Visual-stage errors are recorded per asset (`ocr_status`, metadata
`errors`) and do not by themselves route the file to FAILED; add
`--strict-visual` to make them fatal. Use `--no-visuals`, `--ocr`,
`--no-vision-embed`, `--caption`, `--no-geometry`, and
`--visual-limit-per-doc` to tune behaviour. Before first use, apply the
visual schema: `psql "$SUPABASE_DB_URL" -f ingestion/schema.sql`
(idempotent; also adds the registry visual columns).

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
export SUPABASE_DB_URL='postgresql://postgres:postgres@127.0.0.1:54322/postgres'  # local Supabase; for cloud use the full Session-pooler URL from Project Settings → Database, quoted, with real ref/password
cd ingestion
pip install -r requirements.txt
psql "$SUPABASE_DB_URL" -f schema.sql   # visual tables + registry columns (idempotent)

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
Tests: `python ../tests/test_ingestion.py` (20 tests, stdlib-only OK).

Current PENDING contents at build time: two EPUBs of *Metric Pattern
Cutting for Menswear* and the Aldrich *Metric Pattern Cutting for
Women's Wear* PDF — they will be ingested on the first credentialed run.
