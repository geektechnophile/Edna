# Calling Edna from your agent — MCP client guide

For an agentic AI deployed **outside** Edna (another app, framework, or
machine) that wants to use all of Edna's services. Edna exposes them as
[MCP](https://modelcontextprotocol.io) tools; your agent connects as an MCP
**client**, discovers the tools (`tools/list`), and calls them (`tools/call`).
No Edna code changes are needed on your side — just an MCP client.

Runnable reference implementation: [`examples/python_client.py`](examples/python_client.py).

## 1. Before you connect (Edna side)

Edna must be running (`docker compose up -d` — see [../DEPLOY.md](../DEPLOY.md)):

- MCP endpoint: `http://<edna-host>:<EDNA_MCP_PORT|8766>/mcp`
- If `EDNA_MCP_TOKEN` is set in Edna's `.env`, every HTTP request needs
  header `Authorization: Bearer <token>` (401 otherwise). If unset, no auth
  (trusted networks only).
- Reachability: the agent must be able to TCP-connect to that port. Agent in
  another container on the same Docker network → `http://mcp:8766/mcp`
  (compose service name). Agent on the same host → `http://localhost:8766/mcp`.
  Public internet → put TLS (reverse proxy) in front; don't expose 8766 raw.

## 2. Connect — pick your stack

### A. Python (official `mcp` SDK) — recommended pattern

```python
import asyncio, json
from datetime import timedelta
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

async def main():
    headers = {"Authorization": "Bearer <EDNA_MCP_TOKEN>"}  # omit if no token set
    async with streamablehttp_client(
        "http://<edna-host>:8766/mcp",
        headers=headers,
        timeout=timedelta(minutes=10),   # Edna on CPU can take minutes!
    ) as (read, write, _session_id):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()          # discovery
            result = await session.call_tool("ask_edna", {"question": "..."})
            data = json.loads(result.content[0].text)   # Edna returns JSON text
            if result.isError: ...                      # tool-side error, see §5

asyncio.run(main())
```

`pip install mcp`. The SDK handles the handshake, `Mcp-Session-Id`, and
notifications. **Timeout matters:** the SDK default is 30 s; `ask_edna` /
`analyze_image` run embedding + vector search + a local LLM (often 30 s–3 min
on CPU), so raise it (above, or per-call `read_timeout_seconds=…`).

### B. Config-file clients (Claude Desktop, Cursor, …)

HTTP (deployed Edna):

```json
{ "mcpServers": { "edna": {
    "url": "http://<edna-host>:8766/mcp",
    "headers": { "Authorization": "Bearer <EDNA_MCP_TOKEN>" } } } }
```

Stdio (Edna code on the same machine; the client spawns the server):

```json
{ "mcpServers": { "edna": {
    "command": "python",
    "args": ["/abs/path/to/Edna/mcp_server/edna_mcp_server.py"],
    "env": { "SUPABASE_DB_URL": "…" } } } }
```

### C. Other stacks

- **TypeScript:** `@modelcontextprotocol/sdk` — `StreamableHTTPClientTransport`
  with a `headers` option for the bearer token.
- **LangChain/LangGraph:** `langchain-mcp-adapters` `MultiServerMCPClient`
  with `{"transport": "streamable_http", "url": …, "headers": {...},
  "timeout": …}` → Edna's tools become standard LangChain tools for any
  chat model/agent. **Verified runnable example:
  [`examples/langchain_agent.py`](examples/langchain_agent.py)**
  (`pip install langchain-mcp-adapters langgraph langchain-ollama`;
  direct-call demo without an LLM, `--agent` for the full loop).
- **Raw JSON-RPC (any language):** POST to `/mcp` with headers
  `Content-Type: application/json`, `Accept: application/json, text/event-stream`
  (plus `Authorization`): `initialize` → remember the `Mcp-Session-Id`
  response header → `notifications/initialized` → `tools/list` / `tools/call`.
  The SDKs above exist precisely so you don't hand-roll this.

## 3. The services (all tools)

| Tool | Parameters | Returns (JSON) | Latency |
|---|---|---|---|
| `ask_edna` | `question: string`, `lang?: "en"\|"te"` | `{answer, lang, sources[], retrieved[{slug, heading, similarity}]}` | 10 s–3 min (LLM) |
| `search_corpus` | `query: string`, `top_k?: int` (1–20, default 6), `lang?` | `{lang, results[{slug, lang, heading, similarity, content}]}` | ~seconds (no LLM) |
| `analyze_image` | `image_base64: string`, `mime?: string` (`image/jpeg` default; png/webp/gif ok, ≤8 MB), `question?: string` | `{answer, lang}` | 30 s–3 min (vision+OCR+LLM) |
| `ingest_drive_pending` | `dry_run?: bool`, `limit?: int` | `{returncode, output_tail[], hint?}` | minutes per pass — long timeout |
| `ingestion_status` | — | `{counts{status:int}, failed[{filename, error, updated_at}], db}` | instant |
| `edna_health` | — | `{service, version, stub, tools[], supabase_configured, ollama_host, token_required}` | instant |

Workflow tips: prefer `search_corpus` inside loops (cheap, citable chunks);
use `ask_edna` for the final composed answer; call `edna_health` once at
connect time to verify wiring (`supabase_configured: true`).

## 4. Worked example — one task, three tools

A costing agent researches a hoodie tech pack:

```python
# 1. find the relevant corpus sections (cheap)
hits = parse(await session.call_tool("search_corpus",
        {"query": "hoodie GSM fabric cost BOM", "top_k": 5}))
# 2. inspect the customer's reference photo against the corpus
img = parse(await session.call_tool("analyze_image",
        {"image_base64": b64, "mime": "image/jpeg",
         "question": "Does this hoodie match the corpus fabric guidance?"}))
# 3. compose the final cited answer
ans = parse(await session.call_tool("ask_edna",
        {"question": "Which GSM for a hoodie and what does it cost?"}))
```

(See `examples/python_client.py` for this flow end to end.)

## 5. Errors & retries

- **401 Unauthorized** — missing/wrong bearer token (only when Edna has
  `EDNA_MCP_TOKEN` set). Fix the header; don't retry blindly.
- **Tool errors** (`result.isError == true`, message in content text) —
  Edna-side problems with actionable messages, e.g. `SUPABASE_DB_URL is not
  set…`, `no corpus chunks found - run … load_chunks.py first`, empty
  question, unsupported/oversize image (`please upload a JPG, PNG, WebP or
  GIF`, `larger than 8 MB`). Surface to your user/logic; retrying unchanged
  won't help.
- **Timeouts** — raise client timeout for `ask_edna`/`analyze_image`/
  `ingest_drive_pending` (see §2A). Edna is CPU-bound by design.
- **Empty results** from `search_corpus` → corpus DB empty or query off-topic;
  check `edna_health.supabase_configured`, then Edna's corpus load
  (DEPLOY.md Step 5).

## 5A. Continuous communication from another project

For a long-running agent in a *separate* project, copy
[`examples/edna_connector.py`](examples/edna_connector.py) into that project
and instantiate it **once**. It holds one persistent MCP session with:

- **Heartbeat** — background ping (`heartbeat_loop`) keeps the session warm
  and detects dead connections early.
- **Auto-reconnect** — if Edna's `mcp` service restarts, the next tool call
  re-establishes the session with backoff and retries; no agent restart.
- **Streaming turns** — `chat_stream(question, history)` yields answer text
  as it is generated; pass the growing `history` for multi-turn continuity.
- **Direct calls** — `await edna.call("search_corpus", {...})` anytime,
  bypassing the LLM.

Config is by env (`EDNA_MCP_URL`, `EDNA_MCP_TOKEN`) — put them in the other
project's own `.env`. Smoke-test with `python edna_connector.py` (add
`--agent` for an interactive chat). Non-Python projects use any MCP client
SDK the same way: same URL + `Authorization: Bearer` header.

## 6. Security checklist

- Always set `EDNA_MCP_TOKEN` when 8766 is reachable beyond your own host;
  treat it like an API key (long random, rotatable via `.env` + restart).
- TLS in front for internet exposure; MCP tool calls carry questions/images.
- `ingest_drive_pending` is a write/action tool — gate it on your agent side
  if untrusted prompts can reach it. `analyze_image` uploads are analysed
  ephemerally (not stored) by Edna.

## 7. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Connection refused | Edna `mcp` service down (`docker compose ps`), wrong host/port, firewall |
| 401 on every call | Token mismatch with Edna's `.env`; or header missing |
| Calls time out at 30 s | SDK default timeout — raise it (§2A) |
| `tools/list` empty / handshake error | Wrong URL path — must end in `/mcp`; check `Accept` handling (use an SDK) |
| `supabase_configured: false` | Edna's `.env` missing `SUPABASE_DB_URL` (Edna operator fix) |
| `analyze_image` errors on size/type | ≤8 MB; JPEG/PNG/WebP/GIF; `mime` must match the bytes |
