# Corpus ingestion pipeline

Automated, incremental ingestion of new source files into the Garment
Knowledge Corpus. It watches the local folder
**`PENDING FILES FOR CORPUS`** under the corpus root — **`D:\CORPUS`** on
the operator's Windows host (WSL: `/mnt/d/CORPUS`; Docker: `/corpus`
bind-mounted from `CORPUS_HOST_DIR`) — and for every new file: hashes it
(SHA-256), extracts structured garment knowledge, validates, chunks +
embeds + indexes it into the corpus store, and only then moves the
original into **`COMPLETED FILES FOR CORPUS`**. Failures land in
**`FAILED FILES FOR CORPUS`** with a `<filename>.error.log` beside them.
The sibling **`Garment Knowledge Corpus`** folder is the manual/reference
tree (created if missing; not auto-processed — drop files into PENDING to
ingest them). Re-running is always safe.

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
- In Docker the registry lives on the `ingest-data` volume
  (`EDNA_REGISTRY_DB=/app/ingestion/data/registry.sqlite3`, set in
  compose) so one-off `docker compose run` passes, `--requeue-failed`,
  and the MCP `ingestion_status` tool all share one registry. Without
  it each one-off container would start with an empty registry.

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

Local folders are the default (no Google account, no credentials):

```bash
export SUPABASE_DB_URL='postgresql://postgres:postgres@127.0.0.1:54322/postgres'  # local Supabase; for cloud use the full Session-pooler URL from Project Settings → Database, quoted, with real ref/password
cd ingestion
pip install -r requirements.txt
psql "$SUPABASE_DB_URL" -f schema.sql   # visual tables + registry columns (idempotent)

python ingest.py --dry-run     # list PENDING FILES FOR CORPUS, change nothing
python ingest.py               # one pass
python ingest.py --watch --interval 30 --verbose   # continuous, DEBUG logs
python ingest.py --requeue-failed
```

Corpus root resolution (first match wins): `--local-root` flag →
`CORPUS_LOCAL_ROOT` env → auto-detect `/corpus` (Docker mount),
`/mnt/d/CORPUS` (WSL → Windows D:), `D:\CORPUS` (native Windows).
Single folders can be overridden with `CORPUS_PENDING_DIR`,
`CORPUS_COMPLETED_DIR`, `CORPUS_FAILED_DIR`, `CORPUS_KNOWLEDGE_DIR`.
In Docker, the host folder is bind-mounted via `CORPUS_HOST_DIR` in
`avatar-ui/.env` (Windows Docker Desktop: `CORPUS_HOST_DIR=D:/CORPUS` from
PowerShell, `/mnt/d/CORPUS` from a WSL2 terminal — the daemon rejects
`D:/...` when compose runs in WSL),
e.g. `docker compose run --rm mcp python ingestion/ingest.py --dry-run`
from `avatar-ui/`.

Legacy Google Drive mode (previous default; still supported):

```bash
export GOOGLE_DRIVE_ACCESS_TOKEN=$(gcloud auth print-access-token)  # or GOOGLE_APPLICATION_CREDENTIALS=/path/service-account.json (shared onto the folders)
python ingest.py --source drive            # Drive PENDING → COMPLETED/FAILED by folder ID
# folder IDs default to the project's PENDING/COMPLETED/FAILED folders;
# override with CORPUS_PENDING_FOLDER_ID etc. (see drive_client.py)
```

Logs: console + `ingestion/logs/ingest.log` (INFO/DEBUG/ERROR per file).
Tests: `python ../tests/test_ingestion.py` (stdlib-only OK).

Drop supported files (PDF, EPUB, DOCX, TXT, MD, images, SVG/DXF, …) into
PENDING FILES FOR CORPUS and run a pass — they are moved to COMPLETED
(or FAILED + error log) automatically.
