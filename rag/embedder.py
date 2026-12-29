#!/usr/bin/env python3
"""Embed rag/chunks.jsonl with BAAI/bge-m3 (dense, 1024-dim, EN+TE capable).

Runs locally. First run downloads the model (~2 GB) from HuggingFace and needs
internet; after that it is fully offline.

Input:  rag/chunks.jsonl   (from chunker.py)
Output: rag/embeddings.jsonl — {"id": "<slug>#<ordinal>", "embedding": [1024 floats]}

Usage:  python embedder.py
"""
import json
from pathlib import Path

from sentence_transformers import SentenceTransformer

HERE = Path(__file__).resolve().parent
IN = HERE / "chunks.jsonl"
OUT = HERE / "embeddings.jsonl"
MODEL = "BAAI/bge-m3"          # 1024-dim, multilingual (Telugu supported)
BATCH = 16


def main():
    if not IN.exists():
        raise SystemExit("chunks.jsonl missing — run chunker.py first")

    rows = [json.loads(l) for l in IN.read_text(encoding="utf-8").splitlines() if l.strip()]
    print(f"loading {MODEL} … (first run downloads ~2 GB)")
    model = SentenceTransformer(MODEL)

    texts = [r["content"] for r in rows]
    vecs = model.encode(
        texts,
        batch_size=BATCH,
        normalize_embeddings=True,   # cosine == inner product; matches <=> in pgvector
        show_progress_bar=True,
    )
    dim = len(vecs[0])
    assert dim == 1024, f"expected 1024-dim embeddings, got {dim} — update schema.sql"

    with OUT.open("w", encoding="utf-8") as f:
        for r, v in zip(rows, vecs):
            f.write(
                json.dumps(
                    {"id": r["id"], "embedding": [round(float(x), 6) for x in v]},
                    ensure_ascii=False,
                )
                + "\n"
            )
    print(f"embedded {len(rows)} chunks ({dim}-dim) -> {OUT}")


if __name__ == "__main__":
    main()
