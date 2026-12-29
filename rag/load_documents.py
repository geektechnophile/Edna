#!/usr/bin/env python3
"""Populate garment_knowledge_documents from the corpus markdown — offline.

For a fully local stack (README Option B): reads every
garment-knowledge/en|te/*.md and inserts one row per document, mapping the
category from the slug prefix and collecting source URLs from the Sources
section. No cloud access or password needed.

(Alternative to the psql \\copy mirror from the cloud project; same result
except drive_file_id, which a local install does not need.)

Usage:  python load_documents.py
        python load_documents.py --slug 03-fabrics-and-materials
"""
import argparse
import re
from pathlib import Path

import psycopg2

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CORPUS = ROOT / "garment-knowledge"

CATEGORIES = {
    "01": "design", "02": "technical", "03": "materials", "04": "pattern",
    "05": "sampling", "06": "production", "07": "quality", "08": "costing",
    "09": "persona", "10": "design",
}


def parse_urls(text: str):
    urls = re.findall(r"https?://[^\s)\]>]+", text)
    seen, out = set(), []
    for u in urls:
        u = u.rstrip(".,;")
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--slug", help="load only one document (e.g. 03-fabrics-and-materials)")
    args = ap.parse_args()

    files = sorted(CORPUS.glob("en/[01]*.md")) + sorted(CORPUS.glob("te/[01]*.md"))
    if args.slug:
        files = [f for f in files if f.stem == args.slug]
    if not files:
        raise SystemExit(f"no documents found under {CORPUS}")

    rows = []
    for path in files:
        text = path.read_text(encoding="utf-8")
        m = re.match(r"^#\s+(.+?)\s*$", text, re.M)
        title = m.group(1).strip() if m else path.stem
        slug = path.stem
        category = CATEGORIES.get(slug[:2], "design")
        rows.append((slug, title, category, path.parent.name, text, "|".join(parse_urls(text))))

    import os
    url = os.environ.get("SUPABASE_DB_URL")
    if not url:
        raise SystemExit("set SUPABASE_DB_URL first (local: postgresql://postgres:postgres@127.0.0.1:54322/postgres)")

    conn = psycopg2.connect(url)
    inserted = 0
    with conn:
        with conn.cursor() as cur:
            for slug, title, category, lang, content, sources in rows:
                cur.execute(
                    "DELETE FROM garment_knowledge_documents WHERE slug = %s AND language = %s",
                    (slug, lang),
                )
                cur.execute(
                    """INSERT INTO garment_knowledge_documents
                             (slug, title, category, language, content, source_urls)
                       VALUES (%s, %s, %s, %s, %s, %s)""",
                    (slug, title, category, lang, content, sources),
                )
                inserted += cur.rowcount
            cur.execute("SELECT language, count(*) FROM garment_knowledge_documents GROUP BY language ORDER BY language")
            counts = cur.fetchall()

    print(f"inserted {inserted} documents")
    print("documents table now: " + ", ".join(f"{lang}={n}" for lang, n in counts))
    expected = len(files)
    if inserted != expected:
        print(f"WARNING: expected {expected}")


if __name__ == "__main__":
    main()
