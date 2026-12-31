#!/usr/bin/env python3
"""Automated, incremental ingestion pipeline for the Garment Knowledge Corpus.

Watches (polls) — or runs once against — the local folder
``PENDING FILES FOR CORPUS`` under the corpus root (``D:\\CORPUS`` on the
operator's Windows host; ``/mnt/d/CORPUS`` in WSL; ``/corpus`` in Docker)
and, for every new file:

  1. SHA-256 hashes the content and consults the registry; previously
     ingested files and exact duplicates are skipped.
  2. Parses the format (PDF, EPUB, SVG, DXF, JSON, YAML, CSV, TXT, MD,
     DOCX, images) and extracts structured garment knowledge (pattern
     geometry, measurement ratios, ease formulas, stitch pairs, fabric
     specifications, construction notes).
  3. Validates the extraction, chunks it, embeds it (BAAI/bge-m3) and
     indexes it into Supabase garment_knowledge_documents/chunks
     (or ingestion/out/*.chunks.jsonl when no DB is configured).
  4. ONLY THEN moves the file to COMPLETED FILES FOR CORPUS (original
     filename preserved; timestamp suffix on conflict) and marks the
     registry row completed.
  Failures at any stage: registry row -> failed (attempts+1, error kept),
  file -> FAILED FILES FOR CORPUS plus a ``<name>.error.log`` file,
  ERROR logged. Re-running the pipeline is always safe: indexed hashes
  are resumed at the move step, failed files can be requeued with
  --requeue-failed. The sibling ``Garment Knowledge Corpus`` folder is
  the manual/reference tree (created if missing; not auto-processed —
  drop files into PENDING FILES FOR CORPUS to ingest them).

Usage:
  python ingest.py                      # one pass over local PENDING
  python ingest.py --watch              # poll every 30s forever
  python ingest.py --watch --interval 10 --verbose
  python ingest.py --dry-run            # list only, change nothing
  python ingest.py --local-root ./CORPUS   # explicit root (see Env)
  python ingest.py --requeue-failed     # FAILED -> PENDING, reset registry
  python ingest.py --source drive       # legacy Google Drive mode

Env: CORPUS_LOCAL_ROOT (optional; else auto-detect /corpus, /mnt/d/CORPUS,
     D:\\CORPUS); CORPUS_PENDING_DIR / CORPUS_COMPLETED_DIR /
     CORPUS_FAILED_DIR / CORPUS_KNOWLEDGE_DIR override single folders;
     SUPABASE_DB_URL (optional). Legacy Drive mode (--source drive) uses
     GOOGLE_DRIVE_ACCESS_TOKEN / GOOGLE_APPLICATION_CREDENTIALS and
     CORPUS_*_FOLDER_ID overrides.
"""
import argparse
import logging
import os
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import drive_client as dc
import extract as gx
import indexer
import parsers
import visuals as vx
from registry import Registry, sha256_hex

log = logging.getLogger("corpus-ingest")


def setup_logging(verbose: bool):
    level = logging.DEBUG if verbose else logging.INFO
    log.setLevel(logging.DEBUG)
    fmt = logging.Formatter("%(asctime)s %(levelname)-5s %(message)s")
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(level)
    console.setFormatter(fmt)
    log.addHandler(console)
    log_dir = HERE / "logs"
    log_dir.mkdir(exist_ok=True)
    fh = logging.FileHandler(log_dir / "ingest.log", encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)
    log.addHandler(fh)
    log.propagate = False


class ValidationError(RuntimeError):
    pass


def visual_options_from_args(args) -> vx.VisualOptions:
    """Build VisualOptions from CLI args (tolerant of test stub namespaces)."""
    return vx.VisualOptions(
        enabled=getattr(args, "visuals", True),
        ocr=getattr(args, "ocr", "auto"),
        ocr_lang=getattr(args, "ocr_lang", os.environ.get("CORPUS_OCR_LANG", "eng")),
        vision_embed=getattr(args, "vision_embed", True),
        caption=getattr(args, "caption", "off"),
        geometry=getattr(args, "geometry", True),
        limit=getattr(args, "visual_limit_per_doc", 0) or 0,
        strict=getattr(args, "strict_visual", False),
        out_dir=Path(args.visual_out_dir) if getattr(args, "visual_out_dir", None) else None,
    )


# ── shared per-file processing (bytes in -> indexed) ─────────────────

def process_bytes(name, data, registry, drive_file_id=None, mime_type=None,
                  supabase_url=None, strict=False, require_embeddings=False,
                  visual_options=None):
    """Hash -> parse -> extract -> validate -> chunk/embed/index.

    Returns (outcome, sha) where outcome is 'indexed' or 'duplicate'.
    Raises on any failure; the caller routes the file to FAILED.
    Does NOT move the file — the caller moves after this returns and
    then marks the registry completed, so a crash between indexing and
    moving is resumable (next run sees status=indexed and just moves).
    """
    sha = sha256_hex(data)
    row = registry.get(sha)
    if row and row["status"] in ("indexed", "completed"):
        log.info("[%s] duplicate (sha256 %s…, status=%s) — skipping ingest",
                 name, sha[:12], row["status"])
        return "duplicate", sha

    registry.upsert(sha, name, drive_file_id=drive_file_id,
                    mime_type=mime_type, size_bytes=len(data))
    log.info("[%s] new file sha256=%s… size=%dD", name, sha[:12], len(data))

    log.debug("[%s] parsing format=%s", name, Path(name).suffix)
    registry.set_status(sha, "downloaded")
    doc = parsers.parse_file(Path(name), data)
    log.debug("[%s] parsed title=%r meta=%s", name, doc.title, doc.meta)

    ext = gx.extract(doc, filename=name)
    log.info("[%s] extracted: lang=%s category=%s facts=%d sections=%d chars=%d",
             name, ext.language, ext.category, len(ext.facts),
             len(ext.sections), len(ext.text))

    problems = gx.validate(ext)
    hard = [p for p in problems if not p.startswith("no structured")]
    if strict:
        hard140 = problems
    else:
        hard140 = hard
    if hard140:
        raise ValidationError("; ".join(hard140))
    if problems and not strict:
        log.warning("[%s] validation warning: %s", name, "; ".join(problems))
    registry.set_status(sha, "extracted")
    registry.set_status(sha, "validated")

    # Visual layer: embedded/standalone images, OCR, vision embeddings,
    # captions, and SVG/DXF geometry. Errors are recorded per-asset and
    # only fail the file when --strict-visual is set.
    vopts = visual_options or vx.VisualOptions()
    visual_records = []
    if vopts.enabled:
        visual_records = vx.process_visual_assets(name, data, sha, vopts)
        vsummary = vx.visual_summary(visual_records)
        if visual_records:
            log.info("[%s] visuals: count=%d ocr=%s geometry=%s validation=%s embedded=%s",
                     name, vsummary["visual_count"], vsummary["ocr_status"],
                     vsummary["geometry_status"], vsummary["validation_status"],
                     vsummary["visual_embedded"])
        if vopts.strict and vsummary["has_error"]:
            errs = [e for r in visual_records for e in r.get("metadata", {}).get("errors", [])]
            raise RuntimeError(f"strict visual processing failed: {errs[:3]}")

    result = indexer.index_extract(
        ext, sha, drive_file_id=drive_file_id, supabase_url=supabase_url,
        visual_assets=visual_records)
    if require_embeddings and not result["embedded"]:
        raise RuntimeError("indexing produced no embeddings "
                           "(--require-embeddings); install sentence-transformers "
                           "with network access to the model hub, or drop the flag")
    if visual_records and not result.get("visual_indexed", True):
        raise RuntimeError("visual assets were extracted but could not be stored "
                           "in Supabase — apply ingestion/schema.sql to this "
                           "database (psql \"$SUPABASE_DB_URL\" -f ingestion/schema.sql), "
                           "then requeue and retry")
    if require_embeddings and visual_records and not result.get("visual_embedded"):
        raise RuntimeError("visual indexing produced no embeddings for some assets "
                           "(--require-embeddings); check vision model availability")
    if not result["embedded"]:
        log.warning("[%s] indexed WITHOUT embeddings (target=%s, chunks=%d) — "
                    "re-run embedder to populate vectors", name,
                    result["target"], result["chunks"])
    registry.set_status(sha, "indexed", slug=result["slug"],
                        chunks=result["chunks"], embedded=result["embedded"],
                        visual_count=result.get("visual_count", 0),
                        visual_embedded=result.get("visual_embedded", False),
                        ocr_status=result.get("ocr_status", "not_run"),
                        geometry_status=result.get("geometry_status", "not_run"),
                        validation_status=result.get("validation_status", "not_run"))
    log.info("[%s] indexed: slug=%s chunks=%d embedded=%s visuals=%d target=%s",
             name, result["slug"], result["chunks"], result["embedded"],
             result.get("visual_count", 0), result["target"])
    return "indexed", sha


def error_log_text(name, sha, exc):
    return (f"file: {name}\nsha256: {sha}\nerror: {exc!r}\n\n"
            + traceback.format_exc())


# ── Google Drive source ──────────────────────────────────────────────

class DrivePipeline:
    def __init__(self, args, registry):
        self.args = args
        self.registry = registry
        self.client = dc.DriveClient(service_account=args.service_account)
        self.pending = args.pending_folder
        # Folder IDs are known by default; only look them up/create them by
        # name when a caller explicitly passes an empty ID. Avoiding the
        # parent-folder listing on every startup conserves Drive quota.
        self.completed = args.completed_folder or self.client.ensure_folder(
            args.parent_folder, args.completed_name)
        self.failed = args.failed_folder or self.client.ensure_folder(
            args.parent_folder, args.failed_name)
        log.debug("folders pending=%s completed=%s failed=%s",
                  self.pending, self.completed, self.failed)

    def run_pass(self) -> dict:
        stats = {"seen": 0, "completed": 0, "failed": 0, "skipped": 0}
        files = [f for f in self.client.list_folder(self.pending)
                 if f.get("mimeType") != dc.FOLDER_MIME]
        log.info("Drive PENDING: %d file(s)", len(files))
        if self.args.dry_run:
            for f in files:
                log.info("  [dry-run] would consider %s (%s bytes)",
                         f["name"], f.get("size", "?"))
            stats["seen"] = len(files)
            return stats
        if self.args.limit:
            files = files[:self.args.limit]
        completed_names = self.client.names_in(self.completed)
        failed_names = self.client.names_in(self.failed)
        for f in files:
            stats["seen"] += 1
            self._process_one(f, completed_names, failed_names, stats)
        return stats

    def _process_one(self, f, completed_names, failed_names, stats):
        name, fid = f["name"], f["id"]
        parent = (f.get("parents") or [self.pending])[0]
        sha = None
        try:
            log.debug("[%s] downloading drive id=%s", name, fid)
            data = self.client.download(fid)
            sha = sha256_hex(data)
            outcome, sha = process_bytes(
                name, data, self.registry, drive_file_id=fid,
                mime_type=f.get("mimeType"), supabase_url=self.args.supabase_url,
                strict=self.args.strict, require_embeddings=self.args.require_embeddings,
                visual_options=visual_options_from_args(self.args))
            new_name = dc.DriveClient.conflict_free_name(name, completed_names)
            try:
                self.client.move(fid, self.completed, parent,
                                 new_name if new_name != name else None)
            except Exception as move_exc:
                # Content is indexed; leave the file in PENDING so the next
                # run retries only the verified move (no re-embedding).
                log.error("[%s] indexed but move to COMPLETED failed (%r); "
                          "left in PENDING for next run", name, move_exc)
                stats["failed"] += 1
                return
            completed_names.add(new_name)
            self.registry.set_status(sha, "completed")
            stats["completed"] += 1
            log.info("[%s] -> COMPLETED%s", name,
                     "" if new_name == name else f" as {new_name}")
        except Exception as exc:  # route to FAILED with error log
            stats["failed"] += 1
            sha = sha or sha256_hex(b"")
            log.error("[%s] FAILED: %r", name, exc, exc_info=self.args.verbose)
            self.registry.fail(sha, name, repr(exc))
            try:
                new_name = dc.DriveClient.conflict_free_name(name, failed_names)
                self.client.move(fid, self.failed, parent,
                                 new_name if new_name != name else None)
                failed_names.add(new_name)
                self.client.upload_text(
                    self.failed, f"{new_name}.error.log",
                    error_log_text(name, sha, exc))
                log.info("[%s] -> FAILED with error log", name)
            except Exception as move_exc:
                log.error("[%s] could not move to FAILED (%r); left in PENDING "
                          "for next run", name, move_exc)

    def requeue_failed(self):
        failed_files = self.client.list_folder(self.failed)
        moved = 0
        for row in self.registry.all_failed():
            match = next((f for f in failed_files
                          if f["name"] == row["filename"] or
                          f["name"].startswith(row["filename"] + "-")), None)
            if not match:
                log.warning("failed %s: not found in FAILED folder", row["filename"])
                continue
            try:
                self.client.move(match["id"], self.pending, self.failed)
            except Exception as move_exc:
                log.error("could not requeue %s (%r); left in FAILED",
                          match["name"], move_exc)
                continue
            self.registry.reset_failed(row["sha256"])
            moved += 1
            log.info("requeued %s -> PENDING", match["name"])
        return moved


# ── Local directory source (same semantics, filesystem moves) ───────

PENDING_DIRNAME = "PENDING FILES FOR CORPUS"
COMPLETED_DIRNAME = "COMPLETED FILES FOR CORPUS"
FAILED_DIRNAME = "FAILED FILES FOR CORPUS"
KNOWLEDGE_DIRNAME = "Garment Knowledge Corpus"


def default_local_root() -> Path:
    """Corpus root when neither --local-root nor CORPUS_LOCAL_ROOT is set.

    Order: Docker bind-mount (/corpus), WSL access to the Windows D: drive
    (/mnt/d/CORPUS), native Windows (D:\\CORPUS). Falls back to /corpus
    (LocalPipeline creates the subfolders there)."""
    env = os.environ.get("CORPUS_LOCAL_ROOT")
    if env:
        return Path(env)
    for cand in (Path("/corpus"), Path("/mnt/d/CORPUS"), Path("D:/CORPUS")):
        try:
            if cand.is_dir():
                return cand
        except OSError:
            pass
    return Path("/corpus")


class LocalPipeline:
    def __init__(self, args, registry):
        self.args = args
        self.registry = registry
        root = Path(args.local_root) if getattr(args, "local_root", None) \
            else default_local_root()
        self.root = root
        self.pending = Path(os.environ.get("CORPUS_PENDING_DIR")
                            or root / PENDING_DIRNAME)
        self.completed = Path(os.environ.get("CORPUS_COMPLETED_DIR")
                              or root / COMPLETED_DIRNAME)
        self.failed = Path(os.environ.get("CORPUS_FAILED_DIR")
                           or root / FAILED_DIRNAME)
        self.knowledge = Path(os.environ.get("CORPUS_KNOWLEDGE_DIR")
                              or root / KNOWLEDGE_DIRNAME)
        for d in (self.pending, self.completed, self.failed, self.knowledge):
            d.mkdir(parents=True, exist_ok=True)
        log.debug("local folders root=%s pending=%s completed=%s failed=%s "
                  "knowledge=%s", root, self.pending, self.completed,
                  self.failed, self.knowledge)

    @staticmethod
    def _free_name(dest: Path, name: str) -> str:
        return dc.DriveClient.conflict_free_name(
            name, {p.name for p in dest.iterdir()})

    def run_pass(self) -> dict:
        stats = {"seen": 0, "completed": 0, "failed": 0, "skipped": 0}
        files = sorted(p for p in self.pending.iterdir()
                       if p.is_file() and not p.name.startswith(".")
                       and not p.name.startswith("~$")  # Windows Office lock files
                       and p.suffix.lower() in parsers.SUPPORTED_EXTENSIONS)
        log.info("local PENDING %s: %d file(s)", self.pending, len(files))
        if getattr(self.args, "dry_run", False):
            for p in files:
                log.info("  [dry-run] would consider %s (%s bytes)",
                         p.name, p.stat().st_size)
            stats["seen"] = len(files)
            return stats
        for path in files:
            if self.args.limit and stats["seen"] >= self.args.limit:
                break
            stats["seen"] += 1
            name = path.name
            try:
                outcome, sha = process_bytes(
                    name, path.read_bytes(), self.registry,
                    supabase_url=self.args.supabase_url, strict=self.args.strict,
                    require_embeddings=self.args.require_embeddings,
                    visual_options=visual_options_from_args(self.args))
                dest_name = self._free_name(self.completed, name)
                path.replace(self.completed / dest_name)
                self.registry.set_status(sha, "completed")
                stats["completed"] += 1
                log.info("[%s] -> COMPLETED%s", name,
                         "" if dest_name == name else f" as {dest_name}")
            except Exception as exc:
                stats["failed"] += 1
                sha = sha256_hex(path.read_bytes()) if path.exists() else "unknown"
                log.error("[%s] FAILED: %r", name, exc, exc_info=self.args.verbose)
                self.registry.fail(sha, name, repr(exc))
                dest_name = self._free_name(self.failed, name)
                path.replace(self.failed / dest_name)
                (self.failed / f"{dest_name}.error.log").write_text(
                    error_log_text(name, sha, exc), encoding="utf-8")
                log.info("[%s] -> FAILED with error log", name)
        return stats

    def requeue_failed(self):
        moved = 0
        for row in self.registry.all_failed():
            match = next((p for p in self.failed.iterdir()
                          if p.name == row["filename"] or
                          p.name.startswith(row["filename"].rsplit(".", 1)[0] + "-")), None)
            if match:
                self.registry.reset_failed(row["sha256"])
                match.replace(self.pending / match.name)
                moved += 1
                log.info("requeued %s -> pending", match.name)
        return moved


# ── entry point ──────────────────────────────────────────────────────

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--watch", action="store_true", help="poll forever")
    ap.add_argument("--interval", type=int, default=30, help="watch poll seconds")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--verbose", action="store_true", help="DEBUG logging")
    ap.add_argument("--strict", action="store_true",
                    help="fail validation when no garment facts are found")
    ap.add_argument("--require-embeddings", action="store_true",
                    help="fail (route to FAILED) if embeddings unavailable")
    ap.add_argument("--limit", type=int, default=0, help="process at most N files/pass")
    ap.add_argument("--requeue-failed", action="store_true")
    ap.add_argument("--no-visuals", dest="visuals", action="store_false",
                    help="disable visual extraction/OCR/vision/geometry")
    ap.add_argument("--ocr", choices=["auto", "off", "tesseract", "easyocr"],
                    default="auto", help="OCR backend (default auto)")
    ap.add_argument("--ocr-lang", default=os.environ.get("CORPUS_OCR_LANG", "eng"))
    ap.add_argument("--no-vision-embed", dest="vision_embed", action="store_false",
                    help="skip CLIP image embeddings")
    ap.add_argument("--caption", choices=["off", "ollama"], default="off",
                    help="optional Ollama VLM captions (off by default)")
    ap.add_argument("--no-geometry", dest="geometry", action="store_false",
                    help="skip SVG/DXF geometry parsing/validation")
    ap.add_argument("--visual-limit-per-doc", type=int, default=0,
                    help="max visual assets per file (0 = unlimited)")
    ap.add_argument("--visual-out-dir", default=None,
                    help="directory for extracted visual artifacts")
    ap.add_argument("--strict-visual", action="store_true",
                    help="route file to FAILED if any visual stage records an error")
    ap.add_argument("--local-root", help="local corpus root (default: $CORPUS_LOCAL_ROOT or auto-detected /corpus, /mnt/d/CORPUS, D:\\CORPUS); expects PENDING/COMPLETED/FAILED FILES FOR CORPUS + Garment Knowledge Corpus subfolders")
    ap.add_argument("--source", choices=["local", "drive"],
                    default=os.environ.get("INGEST_SOURCE", "local"),
                    help="local folders (default) or legacy Google Drive")
    ap.add_argument("--registry-db", default=None, help="SQLite registry path")
    ap.add_argument("--supabase-url", default=os.environ.get("SUPABASE_DB_URL"))
    ap.add_argument("--service-account", default=None)
    ap.add_argument("--pending-folder", default=dc.PENDING_FOLDER_ID)
    ap.add_argument("--completed-folder", default=dc.COMPLETED_FOLDER_ID)
    ap.add_argument("--failed-folder", default=dc.FAILED_FOLDER_ID)
    ap.add_argument("--parent-folder", default="0ACthpiCfafIdUk9PVA",
                    help="parent used to create COMPLETED/FAILED sibling folders")
    ap.add_argument("--completed-name", default="COMPLETED FILES FOR CORPUS")
    ap.add_argument("--failed-name", default="FAILED FILES FOR CORPUS")
    args = ap.parse_args(argv)

    setup_logging(args.verbose)
    registry = Registry(Path(args.registry_db) if args.registry_db else None,
                        supabase_url=args.supabase_url)
    use_local = args.source == "local" or bool(args.local_root)
    pipeline = (LocalPipeline(args, registry) if use_local
                else DrivePipeline(args, registry))

    if args.requeue_failed:
        moved = pipeline.requeue_failed()
        log.info("requeued %d failed file(s)", moved)
        registry.close()
        return 0

    try:
        while True:
            stats = pipeline.run_pass()
            log.info("pass done: %s | registry=%s", stats, registry.stats())
            if not args.watch:
                break
            time.sleep(args.interval)
    except KeyboardInterrupt:
        log.info("stopping (watch interrupted)")
    finally:
        registry.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
