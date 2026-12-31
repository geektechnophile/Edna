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
import re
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


GROUNDING_PROMPT = """You are a research agent with access to the Edna garment corpus via MCP tools.
Rules:
- For any factual claim about garments, fabrics, patterns, measurements or
  costing, you MUST call search_corpus and/or ask_edna first and base the
  claim on their output.
- Cite ONLY sources that appear in tool results, written as [slug §heading].
  NEVER invent URLs, document names, or citations.
- If the tools return nothing relevant, say the Edna corpus does not cover
  that topic yet. Do not fill gaps from your own knowledge.
- Show arithmetic transparently (inputs + formula) when costing."""


def _message_texts(messages):
    """Yield text payloads from langchain messages (str or content blocks)."""
    for m in messages:
        content = getattr(m, "content", None)
        if content is None and isinstance(m, dict):
            content = m.get("content")
        if isinstance(content, str):
            yield content
        elif isinstance(content, list):
            for b in content:
                if isinstance(b, dict) and b.get("text"):
                    yield b["text"]
                elif isinstance(b, str):
                    yield b


def verified_citations(messages) -> list:
    """Collect real citations (slug §heading / URLs) from Edna tool results
    in an agent run's messages — the only citations allowed in the answer."""
    seen, out = set(), []
    for text in _message_texts(messages):
        try:
            data = json.loads(text)
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        for row in data.get("results", []):
            key = (row.get("slug"), row.get("heading"))
            if key[0] and key not in seen:
                seen.add(key)
                out.append(f"{key[0]} §{key[1]}")
        for r in data.get("retrieved", []):
            key = (r.get("slug"), r.get("heading"))
            if key[0] and key not in seen:
                seen.add(key)
                out.append(f"{key[0]} §{key[1]}")
        for u in data.get("sources", []):
            if u not in seen:
                seen.add(u)
                out.append(u)
    return out


_URL_RE = re.compile(r"\[[^\]]*\]\(https?://[^)\s]+\)|https?://[^\s)]+")


def strip_unverified_urls(text: str, keep) -> str:
    """Remove markdown links / bare URLs that did not come from tool results
    (small models love inventing example.com citations)."""
    keep = set(keep)

    def repl(m):
        token = m.group(0)
        inner = token[token.find("(") + 1:token.rfind(")")] if "(" in token else token
        return token if inner in keep else ""

    return _URL_RE.sub(repl, text)


def _final_text(messages) -> str:
    return "".join(_message_texts(messages[-1:])).strip()


async def demo_agent() -> None:
    """Full loop with grounding: the model must answer from Edna tool results
    only; invented URLs are stripped and replaced with the verified citation
    list harvested from the actual tool outputs."""
    try:
        from langchain_ollama import ChatOllama
    except ImportError:
        print("agent demo needs: pip install langchain-ollama "
              "(or swap in ChatOpenAI/ChatAnthropic)", file=sys.stderr)
        raise

    model = ChatOllama(
        base_url=os.environ.get("OLLAMA_HOST", "http://localhost:11434"),
        model=os.environ.get("OLLAMA_MODEL", "qwen2.5:7b-instruct"),
        temperature=0,  # deterministic tool use; less creative citation-inventing
    )
    tools = await edna_client().get_tools()
    try:  # langchain 1.x location first, langgraph prebuilt as fallback
        from langchain.agents import create_agent
        agent = create_agent(model, tools, system_prompt=GROUNDING_PROMPT)
    except ImportError:
        from langgraph.prebuilt import create_react_agent
        agent = create_react_agent(model, tools, prompt=GROUNDING_PROMPT)

    result = await agent.ainvoke({"messages": [(
        "user",
        "Using Edna's corpus tools, find the guidance on GSM and costing "
        "for a hoodie and give me a cited summary.")]})
    messages = result["messages"]
    called = [getattr(m, "name", None) for m in messages
              if getattr(m, "type", None) == "tool"]
    print("\ntools called:", [c for c in called if c])
    cites = verified_citations(messages)
    print("\nagent final message:\n",
          strip_unverified_urls(_final_text(messages), cites))
    print("\ncorpus sources (verified from tool results):")
    for c in cites:
        print(" -", c)
    if not cites:
        print(" (none — corpus may not cover this topic yet)")


async def main() -> None:
    await demo_direct_calls()
    if "--agent" in sys.argv:
        await demo_agent()


if __name__ == "__main__":
    asyncio.run(main())
