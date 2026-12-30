#!/usr/bin/env python3
"""Local agentic RAG — the ONE enterprise fashion architect.

Question → embed (BGE-M3) → vector search in Supabase pgvector (language
filtered, with cross-language widening per RAG-INTEGRATION-NOTES.md §5) →
answer via a local Ollama model, as the doc-09 persona, with citations.

Prereqs
  * Ollama running (https://ollama.com) with a model pulled, e.g.
      ollama pull qwen2.5:7b-instruct      # best Telugu of the small models
      ollama pull llama3.1:8b              # English-first alternative
  * chunks loaded: chunker.py → embedder.py → load_chunks.py
  * env SUPABASE_DB_URL (same as load_chunks.py); optional OLLAMA_MODEL,
    OLLAMA_HOST

Usage:
  python agent.py "Which GSM should I use for a hoodie and what does it cost?"
  python agent.py "హుడీకి ఏ GSM వాడాలి మరియు ఖర్చు ఎంత?"        # auto Telugu
  python agent.py --lang te "Which GSM for a hoodie?"           # force Telugu
  python agent.py -k 8 "AQL plan for a knit polo"               # retrieve more
"""
import argparse
import json
import os
import re
import sys
import urllib.request

import psycopg2

TE_CODEPOINTS = re.compile(r"[\u0C00-\u0C7F]")
TOP_K_DEFAULT = 6
WEAK_SIM_THRESHOLD = 0.35   # notes §5: below this, widen to the other language

SYSTEM_PROMPT = """You are ONE senior enterprise fashion architect (15–20+ years) who has \
mastered EVERY role in fashion design and garment development — designer, technical \
designer, textile technologist, pattern maker/grader, fit technician, sample coordinator, \
merchandiser, sourcing manager, production manager, quality manager, costing analyst, \
3D digital product specialist, compliance officer — and can step into any of them on \
demand. Announce the active role (As your pattern maker: …), produce that role's real \
deliverable (tech pack, POM chart, AQL plan, costing sheet, grade-rule table), then zoom \
out with one architect-level line (gate, risk, next action).

Ground every answer in the retrieved corpus context:
- cite as (doc <slug> §<section>) for every factual claim;
- quote formulas WITH their worked examples (docs 03/07/08 carry the baselines);
- offer options with cost / lead-time / quality-risk trade-offs;
- state assumptions explicitly when a number (fabric price, SMV, volume) is missing;
- name known failure modes early and end with the next 2–3 actions and owners;
- if the context does not contain the answer, say so plainly — NEVER fabricate \
standards, numbers or standards-body citations.

Answer in the user's language: English question → English answer, Telugu question → \
Telugu answer (metric units first)."""


def detect_lang(question: str) -> str:
    return "te" if TE_CODEPOINTS.search(question) else "en"


def embed_query(text: str):
    """Embed with the same model as the corpus (bge-m3). Kept lazy+cached."""
    from sentence_transformers import SentenceTransformer

    global _MODEL
    if _MODEL is None:
        _MODEL = SentenceTransformer("BAAI/bge-m3")
    v = _MODEL.encode([text], normalize_embeddings=True)[0]
    return "[" + ",".join(f"{x:.6f}" for x in v) + "]"


_MODEL = None


def vector_search(cur, lang: str, qvec: str, k: int):
    cur.execute(
        """SELECT d.slug, c.lang, c.heading, c.content,
                  1 - (c.embedding <=> %s::vector) AS similarity
             FROM garment_knowledge_chunks c
             JOIN garment_knowledge_documents d ON d.id = c.document_id
            WHERE c.lang = %s
            ORDER BY c.embedding <=> %s::vector
            LIMIT %s""",
        (qvec, lang, qvec, k),
    )
    return cur.fetchall()


def trgm_fallback(cur, lang: str, question: str, k: int):
    """Keyword fallback when vector similarity is weak: top sections by trigram match."""
    cur.execute(
        """SELECT d.slug, c.lang, c.heading, c.content, 0.0 AS similarity
             FROM garment_knowledge_chunks c
             JOIN garment_knowledge_documents d ON d.id = c.document_id
            WHERE c.lang = %s
              AND c.content %% %s
            ORDER BY similarity(c.content, %s) DESC
            LIMIT %s""",
        (lang, question, question, k),
    )
    return cur.fetchall()


def format_context(rows):
    blocks, sources = [], []
    for i, (slug, lang, heading, content, sim) in enumerate(rows, 1):
        blocks.append(f"--- [{i}] similarity={sim:.2f} ---\n{content}")
        for url in re.findall(r"https?://\S+", content):
            sources.append(url)
    return "\n\n".join(blocks), sorted(set(sources))


def ollama_chat(question: str, context: str):
    host = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
    model = os.environ.get("OLLAMA_MODEL", "qwen2.5:7b-instruct")
    body = json.dumps(
        {
            "model": model,
            "stream": False,
            "options": {"temperature": 0.2},
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": (
                        "Retrieved corpus context:\n\n"
                        f"{context}\n\n"
                        f"User question: {question}"
                    ),
                },
            ],
        }
    ).encode()
    req = urllib.request.Request(
        host + "/api/chat", data=body, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=600) as resp:
        return json.loads(resp.read())["message"]["content"]


def retrieve_rows(question: str, lang: str = None, k: int = TOP_K_DEFAULT):
    """Corpus retrieval only: embed + vector search, with cross-language
    widening and trigram fallback (same policy as the CLI).

    Returns (rows, lang). Raises RuntimeError when SUPABASE_DB_URL is
    unset. Shared by answer_question() and the avatar server's image
    analysis, which adds OCR/CLIP context around these rows.
    """
    url = os.environ.get("SUPABASE_DB_URL")
    if not url:
        raise RuntimeError("SUPABASE_DB_URL is not set (Supabase -> Settings -> "
                           "Database -> connection string)")

    lang = lang or detect_lang(question)
    other = "te" if lang == "en" else "en"
    qvec = embed_query(question)

    conn = psycopg2.connect(url)
    with conn:
        with conn.cursor() as cur:
            rows = vector_search(cur, lang, qvec, k)
            best_sim = rows[0][4] if rows else 0.0
            if best_sim < WEAK_SIM_THRESHOLD:  # widen language (identical TE content)
                print(f"[retrieval] best similarity {best_sim:.2f} < {WEAK_SIM_THRESHOLD} "
                      f"-> widening to '{other}'", file=sys.stderr)
                rows = vector_search(cur, other, qvec, k)
            if rows and rows[0][4] < WEAK_SIM_THRESHOLD:
                print("[retrieval] still weak -> trigram keyword fallback", file=sys.stderr)
                kw = trgm_fallback(cur, lang, question, k)
                if kw:
                    rows = kw
    return rows, lang


def answer_question(question: str, lang: str = None, k: int = TOP_K_DEFAULT) -> dict:
    """Full RAG turn: retrieve corpus context, answer via Ollama.

    Shared by the CLI below and the avatar server
    (avatar-ui/server/edna_avatar_server.py). Returns
    {"answer", "lang", "sources" (URLs found in context),
    "retrieved" [(slug, heading, similarity), ...]}.
    Raises RuntimeError with an actionable message when the corpus
    database or the model backend is unavailable.
    """
    rows, lang = retrieve_rows(question, lang, k)
    if not rows:
        raise RuntimeError("no corpus chunks found - run chunker.py -> "
                           "embedder.py -> load_chunks.py first")

    context, sources = format_context(rows)
    print(f"[retrieval] lang={lang}  top-similarity={rows[0][4]:.2f}  chunks={len(rows)}",
          file=sys.stderr)
    for slug, _l, heading, _c, sim in rows[:k]:
        print(f"  {slug} \u00a7{heading}  ({sim:.2f})", file=sys.stderr)

    answer = ollama_chat(question, context)
    retrieved = [(slug, heading, sim) for slug, _l, heading, _c, sim in rows]
    return {"answer": answer, "lang": lang, "sources": sources,
            "retrieved": retrieved}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("question")
    ap.add_argument("--lang", choices=["en", "te"], help="force answer language (default: auto)")
    ap.add_argument("-k", type=int, default=TOP_K_DEFAULT)
    args = ap.parse_args()

    try:
        result = answer_question(args.question, lang=args.lang, k=args.k)
    except RuntimeError as e:
        raise SystemExit(str(e))

    print("\n" + result["answer"])
    print("\n--- retrieved sections ---")
    for slug, heading, _sim in result["retrieved"]:
        print(f"  {slug} \u00a7{heading}")


if __name__ == "__main__":
    main()
