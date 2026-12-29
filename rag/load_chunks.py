#!/usr/bin/env python3
"""Load chunks + embeddings into Supabase Postgres (pgvector).

Prereqs
  * rag/schema.sql has been run in the Supabase SQL Editor
  * env var SUPABASE_DB_URL — Supabase → Project Settings → Database →
    Connection string (Session pooler), e.g.
    postgresql://postgres.<project-ref>:<PASSWORD>@aws-0-ap-south-1.pooler.supabase.com:5432/postgres

Behaviour
  * default: wipes and reloads ALL chunks (the corpus is small — a full
    reload is the simplest way to stay consistent after edits)
  * --slug <slug>: reload only that document's chunks

Usage:  python load_chunks.py
        python load_chunks.py --slug 03-fabrics-and-materials
"""
import argparse
import json
import os
from pathlib import Path

import psycopg2

HERE = Path(__file__).resolve().parent


def vector_literal(v):
    return "[" + ",".join(f"{x:.6f}" for x in v) + "]"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--slug", help="reload only one document's chunks")
    args = ap.parse_args()

    url = os.environ.get("SUPABASE_DB_URL")
    if not url:
        raise SystemExit("set SUPABASE_DB_URL (Supabase → Settings → Database → connection string)")

    chunks_path = HERE / "chunks.jsonl"
    embs_path = HERE / "embeddings.jsonl"
    if not chunks_path.exists() or not embs_path.exists():
        raise SystemExit("run chunker.py and embedder.py first")

    chunks = [json.loads(l) for l in chunks_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    embeddings = {}
    for line in embs_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            embeddings[row["id"]] = row["embedding"]
    if args.slug:
        chunks = [c for c in chunks if c["slug"] == args.slug]
        if not chunks:
            raise SystemExit(f"no chunks for slug {args.slug!r} — run chunker.py --slug {args.slug} first")

    conn = psycopg2.connect(url)
    inserted = 0
    with conn:
        with conn.cursor() as cur:
            if args.slug:
                cur.execute(
                    """DELETE FROM garment_knowledge_chunks
                       WHERE document_id IN (SELECT id FROM garment_knowledge_documents
                                             WHERE slug = %s)""",
                    (args.slug,),
                )
            else:
                cur.execute("DELETE FROM garment_knowledge_chunks")

            for c in chunks:
                cur.execute(
                    """INSERT INTO garment_knowledge_chunks
                             (document_id, lang, category, heading, ordinal, content, embedding)
                       SELECT d.id, %s, d.category, %s, %s, %s, %s::vector
                         FROM garment_knowledge_documents d
                        WHERE d.slug = %s AND d.language = %s""",
                    (
                        c["language"],
                        c["section"],
                        c["ordinal"],
                        c["content"],
                        vector_literal(embeddings[c["id"]]),
                        c["slug"],
                        c["language"],
                    ),
                )
                inserted += cur.rowcount

            cur.execute("SELECT lang, count(*) FROM garment_knowledge_chunks GROUP BY lang ORDER BY lang")
            counts = cur.fetchall()

    total = sum(n for _, n in counts)
    print(f"inserted {inserted} chunks")
    print(f"chunks table now: " + ", ".join(f"{lang}={n}" for lang, n in counts) + f" (total {total})")
    if inserted != len(chunks):
        print(f"WARNING: {len(chunks) - inserted} chunks had no matching documents row — "
              f"check slugs/languages against Supabase")


if __name__ == "__main__":
    main()
