#!/usr/bin/env python3
"""Automated, incremental ingestion pipeline for the Garment Knowledge Corpus.

Watches (polls) — or runs once against — the Google Drive folder
``/PENDING FILES FOR CORPUS`` and, for every new file:

  1. SHA-256 hashes the content and consults the registry; previously
     ingested files and exact duplicates are skipped.
  2. Parses the format (PDF, EPUB, SVG, DXF, JSON, YAML, CSV, TXT, MD,
     DOCX, images) and extracts structured garment knowledge (pattern
     geometry, measurement ratios, ease formulas, stitch pairs, fabric
     specifications, construction notes).
  3. Validates the extraction, chunks it, embeds it (BAAI/bge-m3) and
     indexes it into Supabase garment_knowledge_documents/chunks
     (or ingestion/out/*.chunks.jsonl when no DB is configured).
  4. ONLY THEN moves the file to /COMPLETED FILES FOR CORPUS (original
     filename preserved; timestamp suffix on conflict) and marks the
     registry row completed.
  Failures at any stage: registry row -> failed (attempts+1, error kept),
  file -> /FAILED FILES FOR CORPUS plus a ``<name>.error.log`` upload,
  ERROR logged. Re-running the pipeline is always safe: indexed hashes
  are resumed at the move step, failed files can be requeued with
  --requeue-failed.

Usage:
  python ingest.py                      # one pass over Drive PENDING
  python ingest.py --watch              # poll every 30s forever
  python ingest.py --watch --interval 10 --verbose
  python ingest.py --dry-run            # list only, change nothing
  python ingest.py --local-root ./corpus-root   # local pending/completed/failed tree
  python ingest.py --requeue-failed     # FAILED -> PENDING, reset registry

Env: GOOGLE_DRIVE_ACCESS_TOKEN or GOOGLE_APPLICATION_CREDENTIALS;
     SUPABASE_DB_URL (optional); CORPUS_*_FOLDER_ID overrides.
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


# ── shared per-file processing (bytes in -> indexed) ─────────────────

def process_bytes(name, data, registry, drive_file_id=None, mime_type=None,
                  supabase_url=None, strict=False, require_embeddings=False):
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

    result = indexer.index_extract(
        ext, sha, drive_file_id=drive_file_id, supabase_url=supabase_url)
    if require_embeddings and not result["embedded"]:
        raise RuntimeError("indexing produced no embeddings "
                           "(--require-embeddings); install sentence-transformers "
                           "with network access to the model hub, or drop the flag")
    if not result["embedded"]:
        log.warning("[%s] indexed WITHOUT embeddings (target=%s, chunks=%d) — "
                    "re-run embedder to populate vectors", name,
                    result["target"], result["chunks"])
    registry.set_status(sha, "indexed", slug=result["slug"],
                        chunks=result["chunks"], embedded=result["embedded"])
    log.info("[%s] indexed: slug=%s chunks=%d embedded=%s target=%s",
             name, result["slug"], result["chunks"], result["embedded"],
             result["target"])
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
                strict=self.args.strict, require_embeddings=self.args.require_embeddings)
            new_name = dc.DriveClient.conflict_free_name(name, completed_names)
            self.client.move(fid, self.completed, parent,
                             new_name if new_name != name else None)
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

class LocalPipeline:
    def __init__(self, args, registry):
        self.args = args
        self.registry = registry
        root = Path(args.local_root)
        self.pending, self.completed, self.failed = (
            root / "pending", root / "completed", root / "failed")
        for d in (self.pending, self.completed, self.failed):
            d.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _free_name(dest: Path, name: str) -> str:
        return dc.DriveClient.conflict_free_name(
            name, {p.name for p in dest.iterdir()})

    def run_pass(self) -> dict:
        stats = {"seen": 0, "completed": 0, "failed": 0, "skipped": 0}
        files = sorted(p for p in self.pending.iterdir()
                       if p.is_file() and not p.name.startswith(".")
                       and p.suffix.lower() in parsers.SUPPORTED_EXTENSIONS)
        log.info("local PENDING %s: %d file(s)", self.pending, len(files))
        for path in files:
            if self.args.limit and stats["seen"] >= self.args.limit:
                break
            stats["seen"] += 1
            name = path.name
            try:
                outcome, sha = process_bytes(
                    name, path.read_bytes(), self.registry,
                    supabase_url=self.args.supabase_url, strict=self.args.strict,
                    require_embeddings=self.args.require_embeddings)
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
    ap.add_argument("--local-root", help="local mode: <root>/{pending,completed,failed}")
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
    pipeline = (LocalPipeline(args, registry) if args.local_root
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
