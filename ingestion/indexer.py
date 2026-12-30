#!/usr/bin/env python3
"""Chunk + embed extracted garment knowledge into the corpus store.

Store targets (in order):
  1. Supabase (SUPABASE_DB_URL + psycopg2): upserts one
     garment_knowledge_documents row (slug/lang/category) and replaces
     its garment_knowledge_chunks (repo rag/schema.sql layout, also
     migrated on meridian-poc). Embeddings use BAAI/bge-m3 (1024-dim)
     via sentence-transformers — the same model rag/embedder.py uses.
  2. JSONL fallback (ingestion/out/<slug>.chunks.jsonl): written when
     no DB is configured, so the run is still resumable/inspectable and
     loadable later with rag/load_chunks.py conventions.

If the embedding model cannot be loaded (e.g. offline sandbox), chunks
are stored with NULL embedding and ``embedded=False`` is reported —
callers must treat that as "indexed, embeddings pending", which the
pipeline logs loudly and can gate on with --require-embeddings.
"""
import json
import logging
import os
import re
from pathlib import Path

import visuals as vx

HERE = Path(__file__).resolve().parent
OUT_DIR = HERE / "out"
TARGET, MAX = 2400, 4000
EMBED_MODEL = os.environ.get("CORPUS_EMBED_MODEL", "BAAI/bge-m3")
# Ingestion is a background/batch job and BGE-M3 on an 8GB GPU can OOM when
# other local apps (Ollama, browsers, IDEs) also hold VRAM. Default to CPU
# for reliability; set CORPUS_EMBED_DEVICE=cuda and a small
# CORPUS_EMBED_BATCH_SIZE (e.g. 2-4) on a free GPU for speed.
EMBED_DEVICE = os.environ.get("CORPUS_EMBED_DEVICE", "cpu")
try:
    EMBED_BATCH_SIZE = max(1, int(os.environ.get("CORPUS_EMBED_BATCH_SIZE", "4")))
except ValueError:
    EMBED_BATCH_SIZE = 4
DIM = 1024

log = logging.getLogger(__name__)


def slugify(stem: str, sha12: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-")[:60] or "doc"
    return f"ing-{sha12}-{slug}"


def split_section(body: str):
    paragraphs = [p for p in re.split(r"\n\s*\n", body.strip()) if p.strip()]
    out, cur, size = [], [], 0

    def flush():
        nonlocal cur, size
        if cur:
            out.append("\n\n".join(cur))
            cur, size = [], 0

    for p in paragraphs:
        if p.lstrip().startswith("|"):  # markdown table: atomic
            if cur and size + len(p) <= MAX:
                cur.append(p); size += len(p)
                if size >= TARGET:
                    flush()
            else:
                flush(); out.append(p)
        else:
            if cur and size + len(p) > TARGET and size >= TARGET // 2:
                flush()
            cur.append(p); size += len(p)
            if size >= TARGET:
                flush()
    flush()
    return out


def chunk_extract(ext, slug: str) -> list:
    rows = []
    for heading, body in ext.sections:
        for piece in split_section(body):
            rows.append((heading, piece))
    chunks = []
    for ordinal, (heading, body) in enumerate(rows):
        header = f"[doc: {slug} | section: {heading} | lang: {ext.language}]"
        chunks.append({
            "id": f"{slug}#{ordinal:03d}",
            "slug": slug,
            "language": ext.language,
            "category": ext.category,
            "section": heading,
            "ordinal": ordinal,
            "content": f"{header}\n\n{body}",
            "embedding": None,
        })
    return chunks


_model = None


def _load_embedder(device=None):
    from sentence_transformers import SentenceTransformer

    device = EMBED_DEVICE if device is None else device
    log.info("loading embedding model %s on device=%s batch_size=%d",
             EMBED_MODEL, device, EMBED_BATCH_SIZE)
    return SentenceTransformer(EMBED_MODEL, device=device or None)


def embed_texts(texts: list) -> list:
    """Return list of 1024-dim vectors, or None if model unavailable."""
    global _model
    if _model is None:
        try:
            _model = _load_embedder()
        except Exception as e:  # ImportError, offline download, OOM...
            log.warning("embedding model %s unavailable (%s) — chunks will "
                        "be stored without vectors", EMBED_MODEL, e)
            _model = False
    if _model is False:
        return None
    try:
        vecs = _model.encode(texts, batch_size=EMBED_BATCH_SIZE,
                             normalize_embeddings=True,
                             show_progress_bar=False)
    except Exception as e:
        # A CUDA OOM (common when another local app also holds VRAM) should
        # not lose the whole file: retry once with batch_size=1, moving to
        # CPU first if the failed attempt was on another device.
        is_oom = ("OutOfMemoryError" in type(e).__name__
                  or "out of memory" in str(e).lower())
        if not is_oom:
            raise
        log.warning("embedding ran out of memory on device=%s (%s); "
                    "retrying with batch_size=1", EMBED_DEVICE, e)
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass
        if EMBED_DEVICE != "cpu":
            _model = _load_embedder("cpu")
        vecs = _model.encode(texts, batch_size=1,
                             normalize_embeddings=True,
                             show_progress_bar=False)
    out = []
    for v in vecs:
        vec = [float(x) for x in v]
        if len(vec) != DIM:
            raise ValueError(f"embedding dim {len(vec)} != expected {DIM} "
                             f"for {EMBED_MODEL}")
        out.append(vec)
    return out


def _vector_literal(v):
    return "[" + ",".join(f"{x:.6f}" for x in v) + "]"


def index_to_supabase(url, ext, slug, chunks, drive_file_id=None, source_urls=None,
                      visual_assets=None):
    import psycopg2
    from psycopg2.extras import Json

    content = "\n\n".join(f"## {h}\n{b}" for h, b in ext.sections)
    conn = psycopg2.connect(url)
    visual_ok = True
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO garment_knowledge_documents
                         (slug, title, category, language, content, source_urls, drive_file_id)
                       VALUES (%s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT DO NOTHING""",
                    (slug, ext.title[:300], ext.category, ext.language,
                     content, source_urls, drive_file_id))
                # documents has no unique(slug, language) in schema.sql;
                # resolve the row id by slug+language instead.
                cur.execute(
                    "SELECT id FROM garment_knowledge_documents "
                    "WHERE slug = %s AND language = %s ORDER BY created_at DESC LIMIT 1",
                    (slug, ext.language))
                row = cur.fetchone()
                if row is None:
                    raise RuntimeError(f"document row missing for slug {slug}")
                doc_id = row[0]
                cur.execute("DELETE FROM garment_knowledge_chunks WHERE document_id = %s",
                            (doc_id,))
                for c in chunks:
                    if c["embedding"] is not None:
                        cur.execute(
                            """INSERT INTO garment_knowledge_chunks
                                 (document_id, lang, category, heading, ordinal, content, embedding)
                               VALUES (%s, %s, %s, %s, %s, %s, %s::vector)""",
                            (doc_id, c["language"], c["category"], c["section"],
                             c["ordinal"], c["content"], _vector_literal(c["embedding"])))
                    else:
                        cur.execute(
                            """INSERT INTO garment_knowledge_chunks
                                 (document_id, lang, category, heading, ordinal, content, embedding)
                               VALUES (%s, %s, %s, %s, %s, %s, NULL)""",
                            (doc_id, c["language"], c["category"], c["section"],
                             c["ordinal"], c["content"]))

                # Visual assets in a savepoint: a missing visual schema
                # (not yet migrated) must not roll back the text chunks.
                if visual_assets:
                    visual_ok = False
                    cur.execute("SAVEPOINT visual_assets")
                    try:
                        cur.execute(
                            "DELETE FROM garment_knowledge_visual_assets "
                            "WHERE document_id = %s", (doc_id,))
                        for r in visual_assets:
                            base = (
                                doc_id, r.get("source_sha256", ""), r.get("asset_sha256", ""),
                                r["ordinal"], r.get("source_kind", "embedded_image"),
                                r.get("source_filename"), r.get("page_number"),
                                r.get("locator"), r.get("mime_type"),
                                r.get("width_px"), r.get("height_px"), r.get("byte_size"),
                                r.get("storage_path"), r.get("ocr_status", "pending"),
                                r.get("ocr_text") or None, r.get("ocr_confidence"),
                                r.get("caption"), r.get("caption_source"),
                                r.get("embedding_model"))
                            tail = (
                                Json(r.get("geometry") or {}), Json(r.get("metrics") or {}),
                                r.get("validation_status", "not_run"),
                                Json(r.get("validation_report") or []),
                                Json(r.get("metadata") or {}))
                            insert_sql = (
                                """INSERT INTO garment_knowledge_visual_assets
                                     (document_id, source_sha256, asset_sha256, ordinal,
                                      source_kind, source_filename, page_number, locator,
                                      mime_type, width_px, height_px, byte_size,
                                      storage_path, ocr_status, ocr_text, ocr_confidence,
                                      caption, caption_source, embedding_model, embedding,
                                      geometry, metrics, validation_status,
                                      validation_report, metadata)
                                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                                           %s,%s,%s,%s::vector,%s,%s,%s,%s,%s)
                                   ON CONFLICT (source_sha256, ordinal) DO UPDATE SET
                                     document_id=EXCLUDED.document_id,
                                     asset_sha256=EXCLUDED.asset_sha256,
                                     source_kind=EXCLUDED.source_kind,
                                     page_number=EXCLUDED.page_number,
                                     locator=EXCLUDED.locator,
                                     mime_type=EXCLUDED.mime_type,
                                     width_px=EXCLUDED.width_px, height_px=EXCLUDED.height_px,
                                     byte_size=EXCLUDED.byte_size,
                                     storage_path=EXCLUDED.storage_path,
                                     ocr_status=EXCLUDED.ocr_status,
                                     ocr_text=EXCLUDED.ocr_text,
                                     ocr_confidence=EXCLUDED.ocr_confidence,
                                     caption=EXCLUDED.caption,
                                     caption_source=EXCLUDED.caption_source,
                                     embedding_model=EXCLUDED.embedding_model,
                                     embedding=EXCLUDED.embedding,
                                     geometry=EXCLUDED.geometry, metrics=EXCLUDED.metrics,
                                     validation_status=EXCLUDED.validation_status,
                                     validation_report=EXCLUDED.validation_report,
                                     metadata=EXCLUDED.metadata,
                                     updated_at=now()
                                   RETURNING id""")
                            emb = r.get("embedding")
                            if emb is not None:
                                cur.execute(insert_sql.replace("%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,\n                                           %s,%s,%s,%s,%s,%s,%s,%s,%s",
                                                              "%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,\n                                           %s,%s,%s,%s::vector,%s,%s,%s,%s,%s") if False else insert_sql,
                                            base + (_vector_literal(emb),) + tail)
                            else:
                                cur.execute(insert_sql.replace("embedding,\n                                      geometry", "embedding,\n                                      geometry"),
                                            base + (None,) + tail)
                            row = cur.fetchone()
                            asset_id = row[0] if row else None
                            if asset_id and r.get("ocr_blocks"):
                                for b in r["ocr_blocks"]:
                                    cur.execute(
                                        """INSERT INTO garment_knowledge_visual_ocr_blocks
                                             (asset_id, block_no, text, confidence, bbox)
                                           VALUES (%s,%s,%s,%s,%s)
                                           ON CONFLICT (asset_id, block_no) DO UPDATE SET
                                             text=EXCLUDED.text,
                                             confidence=EXCLUDED.confidence,
                                             bbox=EXCLUDED.bbox""",
                                        (asset_id, b.get("block_no", 0), b.get("text", ""),
                                         b.get("confidence"), Json(b.get("bbox") or {})))
                        cur.execute("RELEASE SAVEPOINT visual_assets")
                        visual_ok = True
                    except Exception as e:
                        cur.execute("ROLLBACK TO SAVEPOINT visual_assets")
                        visual_ok = False
                        log.error("visual indexing failed — visual rows were NOT "
                                  "stored (apply ingestion/schema.sql to this "
                                  "database, then retry): %s", e)
    finally:
        conn.close()
    return visual_ok


def index_to_jsonl(ext, slug, chunks, visual_assets=None) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"{slug}.chunks.jsonl"
    with path.open("w", encoding="utf-8") as fh:
        for c in chunks:
            fh.write(json.dumps(c, ensure_ascii=False, default=str) + "\n")
    if visual_assets:
        vpath = OUT_DIR / f"{slug}.visuals.jsonl"
        with vpath.open("w", encoding="utf-8") as fh:
            for r in visual_assets:
                fh.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    return path


def index_extract(ext, sha256: str, drive_file_id=None, source_urls=None,
                  supabase_url: str = None, visual_assets=None) -> dict:
    """Chunk, embed (best effort), store. Returns result summary dict."""
    slug = slugify(ext.title, sha256[:12])
    chunks = chunk_extract(ext, slug)
    # Visual OCR/caption/geometry summaries are indexed as text chunks too,
    # so the existing text RAG can retrieve visual labels/measurements.
    for rec in visual_assets or []:
        vt = vx.visual_chunk_text(rec)
        if not vt:
            continue
        heading, body = vt
        ordinal = len(chunks)
        header = f"[doc: {slug} | section: {heading} | lang: {ext.language}]"
        chunks.append({
            "id": f"{slug}#v{ordinal:03d}",
            "slug": slug,
            "language": ext.language,
            "category": ext.category,
            "section": heading,
            "ordinal": ordinal,
            "content": f"{header}\n\n{body}",
            "embedding": None,
        })
    if not chunks:
        raise ValueError("no chunks produced from extraction")
    embeddings = embed_texts([c["content"] for c in chunks])
    embedded = embeddings is not None
    if embedded:
        for c, v in zip(chunks, embeddings):
            c["embedding"] = v

    url = supabase_url or os.environ.get("SUPABASE_DB_URL")
    visual_indexed = True
    if url:
        visual_indexed = index_to_supabase(
            url, ext, slug, chunks, drive_file_id=drive_file_id,
            source_urls=source_urls, visual_assets=visual_assets)
        target = "supabase"
    else:
        index_to_jsonl(ext, slug, chunks, visual_assets=visual_assets)
        target = "jsonl"
    summary = vx.visual_summary(visual_assets or [])
    return {"slug": slug, "chunks": len(chunks), "embedded": embedded,
            "target": target, "visual_indexed": bool(visual_indexed), **summary}
