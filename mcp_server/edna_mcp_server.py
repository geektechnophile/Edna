#!/usr/bin/env python3
"""Edna MCP server — exposes Edna's brain to other agents as MCP tools.

Any MCP-capable agent (Claude-based agents, Cursor, custom frameworks with
an MCP client) can connect, discover these tools, and call them:

  ask_edna(question, lang=None)            full RAG answer: persona reply +
                                           source URLs + retrieved chunks
  search_corpus(query, top_k=6, lang=None) retrieval only (no LLM call):
                                           chunk text + doc/heading/similarity
  analyze_image(image_base64, mime, question="")
                                           vision description + OCR + CLIP
                                           neighbours, grounded corpus answer
  ingest_drive_pending(dry_run=False, limit=0)
                                           run one local-folder ingestion pass
                                           (PENDING -> COMPLETED/FAILED)
  ingestion_status()                       registry counts + failed files
  edna_health()                            capabilities/config presence

Transports: stdio (local agents) or streamable-http (deployed service,
default port 8766). Set EDNA_MCP_TOKEN to require
`Authorization: Bearer <token>` on HTTP. Set EDNA_MCP_STUB=1 for canned
responses (client smoke tests / health checks without Supabase or Ollama).

This module imports only the stdlib at top level: the rag agent, the avatar
server (image analysis) and the ingestion registry are imported lazily
inside the tools, exactly like avatar-ui/server/edna_avatar_server.py does.
The `mcp` SDK is imported lazily in create_mcp()/main().

    pip install -r mcp_server/requirements.txt -r rag/requirements.txt \\
        -r ingestion/requirements.txt
    SUPABASE_DB_URL=... python mcp_server/edna_mcp_server.py            # stdio
    SUPABASE_DB_URL=... python mcp_server/edna_mcp_server.py \\
        --transport streamable-http --host 0.0.0.0 --port 8766         # HTTP
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "rag"))                      # agent.py (the brain)
sys.path.insert(0, str(ROOT / "ingestion"))                # registry.py, ingest.py
sys.path.insert(0, str(ROOT / "avatar-ui" / "server"))    # edna_avatar_server.py

TOOL_NAMES = ["ask_edna", "search_corpus", "analyze_image",
              "ingest_drive_pending", "ingestion_status", "edna_health"]


def _stub() -> bool:
    return os.environ.get("EDNA_MCP_STUB") == "1"


def _rag_k() -> int:
    return int(os.environ.get("EDNA_RAG_K", "6"))


# --------------------------------------------------------------------------
# Tool implementations (plain functions; create_mcp() registers them).
# --------------------------------------------------------------------------

def tool_ask_edna(question: str, lang: str | None = None) -> dict:
    """Ask Edna a garment-development question. Answers from the Edna corpus
    (Supabase pgvector over the EN/TE garment-knowledge docs) in the
    enterprise-fashion-architect persona, with citations. Returns the answer
    text, detected/provided language ('en' or 'te'), source URLs found in the
    retrieved context, and the retrieved (slug, heading, similarity) list.
    Raises when the corpus/Ollama backend is unavailable."""
    question = (question or "").strip()
    if not question:
        raise ValueError("question is empty")
    if _stub():
        return {"answer": "[stub] Edna MCP stub answer.", "lang": lang or "en",
                "sources": [], "retrieved": [], "stub": True}
    import agent as A  # rag/agent.py
    res = A.answer_question(question, lang=lang or None, k=_rag_k())
    return {
        "answer": res["answer"],
        "lang": res["lang"],
        "sources": res["sources"],
        "retrieved": [
            {"slug": slug, "heading": heading, "similarity": round(float(sim), 4)}
            for slug, heading, sim in res["retrieved"]
        ],
    }


def tool_search_corpus(query: str, top_k: int = 6, lang: str | None = None) -> dict:
    """Search the Edna garment corpus without generating an answer: embeds the
    query (BGE-M3), returns the nearest chunks (document slug, language,
    heading, full chunk text, cosine similarity), with the same
    cross-language widening / trigram fallback the avatar uses. Cheap enough
    to call in a loop while researching."""
    query = (query or "").strip()
    if not query:
        raise ValueError("query is empty")
    k = max(1, min(int(top_k or 6), 20))
    if _stub():
        return {"lang": lang or "en", "results": [], "stub": True}
    import agent as A  # rag/agent.py
    rows, used_lang = A.retrieve_rows(query, lang=lang or None, k=k)
    return {
        "lang": used_lang,
        "results": [
            {"slug": slug, "lang": row_lang, "heading": heading,
             "similarity": round(float(sim), 4), "content": content}
            for slug, row_lang, heading, content, sim in rows
        ],
    }


def tool_analyze_image(image_base64: str, mime: str = "image/jpeg",
                       question: str = "") -> dict:
    """Analyse a garment image with Edna: vision-model description of what is
    visible, OCR text, CLIP nearest neighbours from the indexed visual
    corpus, and corpus-grounded guidance — combined into one answer by the
    persona LLM under a no-invention instruction. `image_base64` is the raw
    base64 image (JPEG/PNG/WebP/GIF, max 8 MB); `question` optionally steers
    the analysis. Returns {answer, lang}."""
    if _stub():
        return {"answer": "[stub] Edna MCP stub image analysis.", "lang": "en",
                "stub": True}
    import edna_avatar_server as srv  # avatar-ui/server (reuses decode + pipeline)
    data = srv.decode_image({"mime": mime, "base64": image_base64 or ""})
    answer, lang = srv._analyze_image_sync(data, question or "")
    return {"answer": answer, "lang": lang}


def tool_ingest_drive_pending(dry_run: bool = False, limit: int = 0) -> dict:
    """Run one local corpus-ingestion pass now: files in the PENDING
    FILES FOR CORPUS folder (host D:\\CORPUS via CORPUS_HOST_DIR, mounted
    at /corpus in Docker) are extracted, chunked/embedded/indexed into
    Supabase, and moved to COMPLETED FILES FOR CORPUS (or FAILED FILES
    FOR CORPUS with an error log) — the same pipeline as
    ingestion/ingest.py. (Tool name kept as `ingest_drive_pending` for
    client compatibility; ingestion is local-folder based.)
    `dry_run` only lists what would be processed. Returns the CLI return
    code and the tail of its log output. Synchronous: a pass over many
    files can take minutes, so call with a generous client timeout."""
    if _stub():
        return {"stub": True, "returncode": 0, "output_tail": []}
    cmd = [sys.executable, str(ROOT / "ingestion" / "ingest.py")]
    if dry_run:
        cmd.append("--dry-run")
    if limit:
        cmd += ["--limit", str(int(limit))]
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          timeout=3600, cwd=str(ROOT))
    tail = (proc.stdout + proc.stderr).splitlines()[-40:]
    out = {"returncode": proc.returncode, "output_tail": tail}
    if proc.returncode != 0:
        out["hint"] = ("ingestion CLI failed; see output_tail. If it is an "
                       "ImportError, install ingestion/requirements.txt in "
                       "this environment (see mcp_server/README.md).")
    return out


def tool_ingestion_status() -> dict:
    """Report corpus ingestion state from the local SQLite registry:
    per-status document counts and the currently FAILED files (filename +
    error) so an agent can decide whether to requeue/retry. Note the
    registry file lives where the server runs (ingestion/registry.sqlite3
    or $EDNA_REGISTRY_DB); in Docker it sits on the ingest-data volume
    so one-off ingestion passes and this tool share state."""
    if _stub():
        return {"counts": {}, "failed": [], "stub": True}
    import registry as R  # ingestion/registry.py
    reg = R.Registry()
    try:
        failed = []
        for row in reg.all_failed()[:20]:
            failed.append({
                "filename": row.get("filename"),
                "error": row.get("error") or row.get("error_text") or "",
                "updated_at": row.get("updated_at"),
            })
        return {"counts": reg.stats(), "failed": failed, "db": str(reg.db_path)}
    finally:
        reg.close()


def tool_edna_health() -> dict:
    """Health/capability check for Edna over MCP: which tools exist, whether
    the corpus database (SUPABASE_DB_URL) and Ollama are configured, and
    whether HTTP auth is required. Returns booleans/URLs only — never
    secrets."""
    return {
        "service": "edna-mcp",
        "version": 1,
        "stub": _stub(),
        "tools": TOOL_NAMES,
        "supabase_configured": bool(os.environ.get("SUPABASE_DB_URL")),
        "ollama_host": os.environ.get("OLLAMA_HOST", "http://localhost:11434"),
        "token_required": bool(os.environ.get("EDNA_MCP_TOKEN")),
    }


# --------------------------------------------------------------------------
# MCP wiring (lazy SDK import) + transports.
# --------------------------------------------------------------------------

def create_mcp(host: str = "127.0.0.1", port: int = 8766):
    """Build the FastMCP server with Edna's tools registered."""
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP(
        "edna",
        instructions=(
            "Edna is a bilingual (EN/TE) garment-development knowledge agent. "
            "Use ask_edna for a complete cited answer, search_corpus for raw "
            "retrieved chunks without LLM cost, analyze_image for garment "
            "photos/labels/diagrams, and the ingestion tools to add new "
            "local-folder documents to the corpus."
        ),
        host=host,
        port=port,
    )
    mcp.tool(name="ask_edna")(tool_ask_edna)
    mcp.tool(name="search_corpus")(tool_search_corpus)
    mcp.tool(name="analyze_image")(tool_analyze_image)
    mcp.tool(name="ingest_drive_pending")(tool_ingest_drive_pending)
    mcp.tool(name="ingestion_status")(tool_ingestion_status)
    mcp.tool(name="edna_health")(tool_edna_health)
    return mcp


def main(argv=None):
    ap = argparse.ArgumentParser(description="Edna MCP server")
    ap.add_argument("--transport", choices=["stdio", "streamable-http"],
                    default=os.environ.get("EDNA_MCP_TRANSPORT", "stdio"))
    ap.add_argument("--host", default=os.environ.get("EDNA_MCP_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int,
                    default=int(os.environ.get("EDNA_MCP_PORT", "8766")))
    args = ap.parse_args(argv)

    mcp = create_mcp(host=args.host, port=args.port)
    token = os.environ.get("EDNA_MCP_TOKEN", "")

    if args.transport == "stdio":
        print("[edna-mcp] stdio transport", file=sys.stderr, flush=True)
        mcp.run(transport="stdio")
        return

    # streamable-http
    if token:
        import uvicorn
        from starlette.middleware.base import BaseHTTPMiddleware
        from starlette.responses import JSONResponse

        async def _bearer_auth(request, call_next):
            if request.headers.get("authorization") == f"Bearer {token}":
                return await call_next(request)
            return JSONResponse({"error": "unauthorized"}, status_code=401)

        app = mcp.streamable_http_app()
        app.add_middleware(BaseHTTPMiddleware, dispatch=_bearer_auth)
        print(f"[edna-mcp] http://{args.host}:{args.port}/mcp (bearer auth on)",
              file=sys.stderr, flush=True)
        uvicorn.run(app, host=args.host, port=args.port)
    else:
        print(f"[edna-mcp] http://{args.host}:{args.port}/mcp "
              "(no auth: EDNA_MCP_TOKEN unset — trusted networks only)",
              file=sys.stderr, flush=True)
        mcp.run(transport="streamable-http")


if __name__ == "__main__":
    main()
