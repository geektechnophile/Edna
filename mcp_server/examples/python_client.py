#!/usr/bin/env python3
"""Minimal Edna MCP client — copy this pattern into your agent.

Connects to a deployed Edna MCP server over streamable HTTP, discovers the
tools, and calls each service once. Works against a real Edna (needs
SUPABASE_DB_URL/Ollama on the Edna side) or a stub (EDNA_MCP_STUB=1).

Setup:
    pip install mcp
    EDNA_MCP_URL=http://localhost:8766/mcp EDNA_MCP_TOKEN=<token> \
        python mcp_server/examples/python_client.py
    # add --with-ingest to also demo a dry-run ingestion pass

The official SDK handles the MCP handshake (initialize), the session id,
and notifications — your code only does list_tools + call_tool. Note the
10-minute timeout: Edna answers on CPU (embedding + local LLM) can take
minutes, far beyond the SDK's 30s default.
"""
import asyncio
import base64
import json
import os
import sys
from datetime import timedelta

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

URL = os.environ.get("EDNA_MCP_URL", "http://localhost:8766/mcp")
TOKEN = os.environ.get("EDNA_MCP_TOKEN", "")

# 1x1 transparent PNG — stands in for a real garment photo in this demo.
TINY_PNG_B64 = base64.b64encode(bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c6360000000020001e221bc330000000049454e44ae426082"
)).decode()


def parse(result) -> dict:
    """Edna tools return one JSON text content block; tool-side errors come
    back as isError results (not exceptions) — surface them loudly."""
    text = result.content[0].text if result.content else "{}"
    if getattr(result, "isError", False):
        raise RuntimeError(f"Edna tool error: {text}")
    return json.loads(text)


async def main() -> None:
    headers = {"Authorization": f"Bearer {TOKEN}"} if TOKEN else None
    async with streamablehttp_client(
        URL, headers=headers, timeout=timedelta(minutes=10)
    ) as (read, write, _session_id):
        async with ClientSession(read, write) as session:
            await session.initialize()  # handshake; SDK manages session id

            tools = await session.list_tools()
            print("== tools ==")
            for t in tools.tools:
                params = ", ".join(t.inputSchema.get("required", []))
                print(f"  {t.name}({params})")

            print("\n== edna_health ==")
            print(json.dumps(parse(await session.call_tool("edna_health", {})), indent=2))

            print("\n== search_corpus (retrieval only, cheap) ==")
            found = parse(await session.call_tool(
                "search_corpus", {"query": "seam allowance for denim jeans", "top_k": 3}))
            for row in found["results"]:
                preview = " ".join(row["content"].split())[:120]
                print(f'  [{row["similarity"]:.2f}] {row["slug"]} §{row["heading"]}: '
                      f'{preview}…')

            print("\n== ask_edna (full cited answer) ==")
            ans = parse(await session.call_tool(
                "ask_edna",
                {"question": "Which GSM should I use for a hoodie, and what does it cost?"}))
            print(ans["answer"])
            print("sources:", ans["sources"])

            print("\n== analyze_image ==")
            img = parse(await session.call_tool(
                "analyze_image",
                {"image_base64": TINY_PNG_B64, "mime": "image/png",
                 "question": "Describe this image and relate it to corpus guidance."}))
            print(img["answer"])

            print("\n== ingestion_status ==")
            print(json.dumps(parse(await session.call_tool("ingestion_status", {})), indent=2))

            if "--with-ingest" in sys.argv:
                print("\n== ingest_drive_pending (dry run) ==")
                print(json.dumps(parse(await session.call_tool(
                    "ingest_drive_pending", {"dry_run": True})), indent=2))


if __name__ == "__main__":
    asyncio.run(main())
