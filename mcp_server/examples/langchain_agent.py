#!/usr/bin/env python3
"""Call Edna from a LangChain/LangGraph agent via MCP.

Setup (agent side):
    pip install langchain-mcp-adapters langgraph langchain-ollama
    # any chat model works (OpenAI/Anthropic/Ollama…) — this example uses
    # a local Ollama model by default, matching a typical Edna host.

Run:
    EDNA_MCP_URL=http://localhost:8766/mcp EDNA_MCP_TOKEN=<token> \
        python mcp_server/examples/langchain_agent.py            # direct tool calls
    EDNA_MCP_URL=http://<edna-host>:8766/mcp EDNA_MCP_TOKEN=<token> \
        python mcp_server/examples/langchain_agent.py --agent    # + LLM agent loop

Env: EDNA_MCP_URL (default http://localhost:8766/mcp), EDNA_MCP_TOKEN
(bearer header; omit if Edna has no token set), OLLAMA_HOST /
OLLAMA_MODEL for the demo agent's chat model.

Key points vs the raw SDK client (python_client.py):
- MultiServerMCPClient turns Edna's MCP tools into standard LangChain tools;
  each call opens its own MCP session — no manual session handling.
- Raise the timeouts: Edna answers on CPU (embedding + local LLM) and the
  adapter/SDK defaults are far too short.
"""
import asyncio
import json
import os
import sys
from datetime import timedelta

from langchain_mcp_adapters.client import MultiServerMCPClient

URL = os.environ.get("EDNA_MCP_URL", "http://localhost:8766/mcp")
TOKEN = os.environ.get("EDNA_MCP_TOKEN", "")


def edna_client() -> MultiServerMCPClient:
    conn = {
        "transport": "streamable_http",
        "url": URL,
        # Edna answers can take minutes on CPU — never accept the 30s default.
        "timeout": timedelta(minutes=10),
        "sse_read_timeout": timedelta(minutes=15),
    }
    if TOKEN:
        conn["headers"] = {"Authorization": f"Bearer {TOKEN}"}
    return MultiServerMCPClient({"edna": conn})


def _as_json(result) -> dict:
    """Edna tools return JSON; the adapter hands it back as a text string or
    a list of MCP content blocks ([{"type": "text", "text": "{...}"}]) when
    called directly. (Inside an agent loop the framework unwraps this for
    the model automatically — this helper is only for direct calls.)"""
    if isinstance(result, dict):
        return result
    if isinstance(result, str):
        return json.loads(result)
    text = "".join(b.get("text", "") if isinstance(b, dict) else str(b)
                   for b in result)
    return json.loads(text)


async def demo_direct_calls() -> None:
    """Call Edna tools directly (no LLM) — proves transport + auth + config."""
    tools = await edna_client().get_tools()
    print("tools:", [t.name for t in tools])
    by_name = {t.name: t for t in tools}

    data = _as_json(await by_name["search_corpus"].ainvoke(
        {"query": "seam allowance for denim jeans", "top_k": 3}))
    print("\nsearch_corpus:")
    for row in data["results"]:
        preview = " ".join(row["content"].split())[:120]
        print(f'  [{row["similarity"]:.2f}] {row["slug"]} §{row["heading"]}: '
              f'{preview}…')

    data = _as_json(await by_name["ask_edna"].ainvoke(
        {"question": "Which GSM should I use for a hoodie, and what does it cost?"}))
    print("\nask_edna:\n", data["answer"])
    print("sources:", data["sources"])


async def demo_agent() -> None:
    """Full loop: your chat model decides when/how to call Edna's tools."""
    try:
        from langchain_ollama import ChatOllama
    except ImportError as e:
        print("agent demo needs: pip install langchain-ollama "
              "(or swap in ChatOpenAI/ChatAnthropic)", file=sys.stderr)
        raise
    try:  # langgraph < 1.0 vs langchain 1.x factory location
        from langgraph.prebuilt import create_react_agent as make_agent
    except ImportError:
        from langchain.agents import create_agent as make_agent

    model = ChatOllama(
        base_url=os.environ.get("OLLAMA_HOST", "http://localhost:11434"),
        model=os.environ.get("OLLAMA_MODEL", "qwen2.5:7b-instruct"),
    )
    tools = await edna_client().get_tools()
    agent = make_agent(model, tools)
    result = await agent.ainvoke({"messages": [(
        "user",
        "Using Edna's corpus tools, find the guidance on GSM and costing "
        "for a hoodie and give me a cited summary.")]})
    print("\nagent final message:\n", result["messages"][-1].content)


async def main() -> None:
    await demo_direct_calls()
    if "--agent" in sys.argv:
        await demo_agent()


if __name__ == "__main__":
    asyncio.run(main())
