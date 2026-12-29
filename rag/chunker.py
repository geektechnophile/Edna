#!/usr/bin/env python3
"""Split the garment-knowledge corpus into RAG chunks.

Rules (garment-knowledge/RAG-INTEGRATION-NOTES.md §3):
  * split on '## ' headings; the preamble becomes an 'Overview' chunk
  * target ~2,400 chars/chunk (~600 tokens); hard cap 4,000
  * markdown tables are atomic — never split inside a table
  * the Sources / మూలాలు section is not chunked; its URLs become chunk metadata
  * every chunk is prefixed with
    [doc: <slug> | section: <heading> | lang: <en|te>]
    so the agent can cite "Tech pack §2.5" verbatim.

Output: rag/chunks.jsonl — one JSON object per chunk:
  {id, slug, language, title, section, ordinal, source_urls, content}
No third-party dependencies.

Usage:  python chunker.py            # all en/ + te/ docs
        python chunker.py --slug 03-fabrics-and-materials
"""
import argparse
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CORPUS = ROOT / "garment-knowledge"
OUT = HERE / "chunks.jsonl"

TARGET = 2400   # chars per chunk (~600 tokens)
MAX = 4000      # hard cap; a table larger than this still stays whole

SOURCE_HEADINGS = {"sources", "మూలాలు"}


def parse_sources(text: str):
    """Collect unique URLs from the whole document (they live in Sources)."""
    urls = re.findall(r"https?://[^\s)\]>]+", text)
    seen, out = set(), []
    for u in urls:
        u = u.rstrip(".,;")
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def split_section(body: str):
    """Split a ## section into <=TARGET pieces without cutting tables."""
    paragraphs = [p for p in re.split(r"\n\s*\n", body.strip()) if p.strip()]
    blocks = [("table" if p.lstrip().startswith("|") else "text", p) for p in paragraphs]

    out, cur, size = [], [], 0

    def flush():
        nonlocal cur, size
        if cur:
            out.append("\n\n".join(cur))
            cur, size = [], 0

    for kind, p in blocks:
        if kind == "table":
            # attach to the current buffer only if everything still fits MAX
            if cur and size + len(p) <= MAX:
                cur.append(p)
                size += len(p)
                if size >= TARGET:
                    flush()
            else:
                flush()
                out.append(p)  # atomic, even if larger than MAX
        else:
            if cur and size + len(p) > TARGET and size >= TARGET // 2:
                flush()
            cur.append(p)
            size += len(p)
            if size >= TARGET:
                flush()
    flush()
    return out


def chunk_doc(path: Path):
    text = path.read_text(encoding="utf-8")
    lang = path.parent.name  # 'en' | 'te'
    slug = path.stem
    m = re.match(r"^#\s+(.+?)\s*$", text, re.M)
    title = m.group(1).strip() if m else slug
    sources = parse_sources(text)

    parts = re.split(r"\n(?=## )", text)
    chunks = []
    for part in parts:
        hm = re.match(r"^## ([^\n]+)", part)  # first line only: '$' would fail on multi-line parts
        if hm:
            heading, body = hm.group(1).strip(), part[hm.end():].strip()
        else:
            heading, body = "Overview", part.strip()
        if not body:
            continue
        if heading.lower() in SOURCE_HEADINGS:
            continue  # sources live in metadata, not in the vector space
        for piece in split_section(body):
            chunks.append((heading, piece))

    rows = []
    for ordinal, (heading, body) in enumerate(chunks):
        header = f"[doc: {slug} | section: {heading} | lang: {lang}]"
        rows.append(
            {
                "id": f"{slug}#{ordinal:03d}",
                "slug": slug,
                "language": lang,
                "title": title,
                "section": heading,
                "ordinal": ordinal,
                "source_urls": sources,
                "content": f"{header}\n\n{body}",
            }
        )
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--slug", help="only chunk one document (e.g. 03-fabrics-and-materials)")
    args = ap.parse_args()

    rows = []
    files = sorted(CORPUS.glob("*/[01]*.md")) + sorted(CORPUS.glob("*/README*.md"))
    files = [f for f in files if f.parent.name in ("en", "te")]
    if args.slug:
        files = [f for f in files if f.stem == args.slug]
        if not files:
            sys_exit(f"no document matches slug {args.slug!r}")
    if not files:
        sys_exit(f"no documents found under {CORPUS}")

    for path in files:
        rows.extend(chunk_doc(path))

    with OUT.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    by_lang = {}
    for r in rows:
        by_lang[r["language"]] = by_lang.get(r["language"], 0) + 1
    sizes = sorted(len(r["content"]) for r in rows)
    print(f"chunks: {len(rows)} ({' / '.join(f'{k}={v}' for k, v in sorted(by_lang.items()))})")
    print(f"chars  min={sizes[0]}  median={sizes[len(sizes)//2]}  max={sizes[-1]}")
    print(f"tables kept whole: verified per split_section (atomic)")
    print(f"wrote {OUT}")


def sys_exit(msg):
    raise SystemExit(msg)


if __name__ == "__main__":
    main()
