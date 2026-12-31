# Edna MCP server

Exposes Edna (the garment-corpus RAG brain behind the avatar UI and the
`rag/agent.py` CLI) as **MCP tools**, so any MCP-capable agent deployed
separately can call Edna and compose its results into its own task flow.

## Tools

| Tool | What it does |
|---|---|
| `ask_edna(question, lang?)` | Full cited answer from the corpus (BGE-M3 → Supabase pgvector → Ollama persona). Returns `answer`, `lang` (`en`/`te`), `sources`, `retrieved`. |
| `search_corpus(query, top_k=6, lang?)` | Retrieval only — nearest chunks with slug/heading/text/similarity. No LLM call. |
| `analyze_image(image_base64, mime, question?)` | Vision description + OCR + CLIP neighbours + grounded answer for a garment photo/label/diagram (max 8 MB). |
| `ingest_drive_pending(dry_run?, limit?)` | Runs one local-folder ingestion pass (PENDING FILES FOR CORPUS → COMPLETED/FAILED under the corpus root) via the existing `ingestion/ingest.py` CLI. Synchronous — allow a long client timeout. |
| `ingestion_status()` | Registry counts by status + currently failed files. |
| `edna_health()` | Tool list + config presence (Supabase/Ollama/auth) for capability checks. |

## Run it

### Docker (recommended)

```bash
cd avatar-ui
# in .env: SUPABASE_DB_URL=..., OLLAMA_HOST=..., and for remote agents:
# EDNA_MCP_TOKEN=<a long random secret>
docker compose up -d --build mcp
# MCP endpoint: http://<host>:8766/mcp   (EDNA_MCP_PORT overrides the host port)
```

The `mcp` compose service reuses the avatar server image (same brain deps)
and runs `mcp_server/edna_mcp_server.py --transport streamable-http`.

### Local / stdio (agent spawns the process)

```bash
pip install -r mcp_server/requirements.txt -r rag/requirements.txt -r ingestion/requirements.txt
SUPABASE_DB_URL=... python mcp_server/edna_mcp_server.py
# add -t streamable-http equivalents:
# python mcp_server/edna_mcp_server.py --transport streamable-http --host 0.0.0.0 --port 8766
```

Env vars: `EDNA_MCP_TRANSPORT` (`stdio`|`streamable-http`),
`EDNA_MCP_HOST`, `EDNA_MCP_PORT` (8766), `EDNA_MCP_TOKEN` (bearer auth,
HTTP only), `EDNA_MCP_STUB=1` (canned responses — health/smoke checks
without Supabase/Ollama), plus the usual `SUPABASE_DB_URL`, `OLLAMA_HOST`,
`OLLAMA_MODEL`, `EDNA_RAG_K`.

## Connect an agent

Stdio (e.g. Claude Desktop / Cursor-style clients):

```json
{
  "mcpServers": {
    "edna": {
      "command": "python",
      "args": ["/absolute/path/to/Edna/mcp_server/edna_mcp_server.py"],
      "env": { "SUPABASE_DB_URL": "..." }
    }
  }
}
```

Streamable HTTP (deployed Edna, remote agent):

```json
{
  "mcpServers": {
    "edna": {
      "url": "http://<host>:8766/mcp",
      "headers": { "Authorization": "Bearer <EDNA_MCP_TOKEN>" }
    }
  }
}
```

Programmatic clients just need the standard MCP client session
(`list_tools` → `call_tool("ask_edna", {"question": "..."})`).

## Calling Edna from your agent

External-agent integration guide (connection options for Python/TypeScript/
LangChain/config clients, per-tool parameters and errors, security):
**[CLIENT_GUIDE.md](CLIENT_GUIDE.md)** — with a runnable reference client in
[`examples/python_client.py`](examples/python_client.py).

## Notes

- **Auth:** with `EDNA_MCP_TOKEN` set, HTTP requires
  `Authorization: Bearer <token>`. Without it the endpoint is unauthenticated
  — trusted networks / localhost only. Put TLS in front if reachable from
  the internet.
- **Cost/latency:** `ask_edna`/`analyze_image` run embedding + vector
  search + an Ollama generation (seconds); `search_corpus` skips the LLM.
  `ingest_drive_pending` can take minutes for many files.
- **Ingestion status** reads the SQLite registry next to this deployment
  (`ingestion/registry.sqlite3`); in Docker that file is container-local
  unless you mount a volume — handy for a single loop, not fleet-wide
  bookkeeping.
- Tests: `python3 tests/test_mcp_server.py` (stdlib; tools tested with the
  brain stubbed — the live transport is a manual smoke test).
