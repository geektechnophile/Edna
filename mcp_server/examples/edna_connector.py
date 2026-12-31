#!/usr/bin/env python3
"""Reusable Edna MCP connector for OTHER projects' agentic AIs.

Copy this single file into your other project, install deps in THAT
project's venv, set env vars, instantiate once, reuse forever:

    pip install mcp langchain-mcp-adapters langchain-ollama   # in YOUR venv
    cp edna_connector.py <your-project>/

    # .env of your project (never commit):
    # EDNA_MCP_URL=http://localhost:8766/mcp
    # EDNA_MCP_TOKEN=<same token as Edna's avatar-ui/.env>

    from edna_connector import EdnaConnector
    edna = EdnaConnector()                    # reads env
    health = await edna.call("edna_health")   # direct tool call
    async for text in edna.chat_stream("..."):  # agent loop, streamed
        print(text, end="", flush=True)

Continuous communication guarantees:
- ONE persistent MCP session (streamable HTTP) reused for every call —
  no handshake per message.
- Heartbeat: background edna ping keeps the session warm and detects
  dead connections early (heartbeat_loop).
- Auto-reconnect with backoff: if the Edna server restarts or drops,
  the next call re-establishes the session and retries (call()).
- Long timeouts (10 min tools / 15 min SSE) because Edna is CPU-bound.
- chat_stream() reloads LangChain tools from the CURRENT session each
  turn, so after a reconnect the agent transparently uses fresh tools.

Run standalone to smoke-test your connection:
    python edna_connector.py            # health + tools + search + reconnect demo
    python edna_connector.py --agent    # interactive multi-turn chat
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
from contextlib import AsyncExitStack
from datetime import timedelta

log = logging.getLogger("edna_connector")

try:  # mcp SDK renamed this in newer versions; both names exist in 1.x
    from mcp.client.streamable_http import streamablehttp_client
except ImportError:  # pragma: no cover
    from mcp.client.streamable_http import streamable_http_client as streamablehttp_client


def _result_payload(result) -> dict:
    """Unwrap a CallToolResult into a plain dict (JSON when possible)."""
    texts = []
    for block in getattr(result, "content", []) or []:
        if hasattr(block, "text"):
            texts.append(block.text)
        elif isinstance(block, dict) and "text" in block:
            texts.append(block["text"])
    text = "\n".join(texts).strip()
    payload = None
    if text:
        try:
            payload = json.loads(text)
        except Exception:
            payload = None
    if isinstance(payload, dict):
        if getattr(result, "isError", False):
            payload.setdefault("_is_error", True)
        return payload
    out = {"result": payload if payload is not None else text}
    if getattr(result, "isError", False):
        out["_is_error"] = True
    return out


class EdnaConnector:
    """One persistent, self-healing session to the Edna MCP server."""

    def __init__(self, url: str | None = None, token: str | None = None,
                 tool_timeout_s: float = 600, sse_timeout_s: float = 900):
        self.url = url or os.environ.get("EDNA_MCP_URL", "http://localhost:8766/mcp")
        self.token = token if token is not None else os.environ.get("EDNA_MCP_TOKEN", "")
        self.tool_timeout = timedelta(seconds=tool_timeout_s)
        self.sse_timeout = timedelta(seconds=sse_timeout_s)
        self.headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        self.session = None
        self._stack: AsyncExitStack | None = None
        self._tool_names: list[str] = []
        self._lock = asyncio.Lock()

    # -- lifecycle ------------------------------------------------------
    async def _open(self) -> None:
        """Single connection attempt: transport + session + initialize."""
        self._stack = AsyncExitStack()
        read, write, _get_session_id = await self._stack.enter_async_context(
            streamablehttp_client(
                self.url,
                headers=self.headers or None,
                timeout=self.tool_timeout,
                sse_read_timeout=self.sse_timeout,
            ))
        from mcp import ClientSession
        # entering the session context starts its receive loop — required,
        # otherwise responses are never dispatched and calls hang
        self.session = await self._stack.enter_async_context(
            ClientSession(read, write))
        await self.session.initialize()
        listed = await self.session.list_tools()
        self._tool_names = [t.name for t in listed.tools]
        log.info("connected to Edna MCP at %s — tools: %s", self.url, self._tool_names)

    async def _drop(self) -> None:
        """Tear down the current (possibly dead) session, best effort."""
        if self._stack is not None:
            try:
                await self._stack.aclose()
            except Exception:
                pass
            self._stack = None
        self.session = None
        self._tool_names = []

    async def ensure_connected(self) -> None:
        """Connect if needed, retrying with backoff (1s, 2s, 4s)."""
        if self.session is not None:
            return
        async with self._lock:
            if self.session is not None:
                return
            last_exc = None
            for attempt in range(3):
                try:
                    await self._open()
                    return
                except Exception as e:  # connection refused, DNS, handshake...
                    last_exc = e
                    await self._drop()
                    delay = min(2 ** attempt, 8)
                    log.warning("Edna connect attempt %d failed (%s); retry in %ds",
                                attempt + 1, e, delay)
                    await asyncio.sleep(delay)
            raise RuntimeError(
                f"cannot connect to Edna MCP at {self.url}: {last_exc}. "
                "Is the Edna 'mcp' service up? (docker compose ps)")

    async def force_reconnect(self) -> None:
        """Drop the session and reconnect (e.g. after Edna restarted)."""
        await self._drop()
        await self.ensure_connected()

    async def close(self) -> None:
        await self._drop()

    # -- calls ----------------------------------------------------------
    async def list_tool_names(self) -> list[str]:
        await self.ensure_connected()
        return list(self._tool_names)

    async def call(self, name: str, arguments: dict | None = None) -> dict:
        """Call one Edna tool over the persistent session.

        Retries up to 3 times, reconnecting between attempts — this is
        what makes communication continuous across Edna restarts.
        Tool-level errors (isError) are returned as {'_is_error': True, ...}
        rather than raised; connection errors are retried then raised.
        """
        last_exc = None
        for attempt in range(3):
            try:
                await self.ensure_connected()
                result = await self.session.call_tool(name, arguments or {})
                return _result_payload(result)
            except Exception as e:
                last_exc = e
                log.warning("tool call %s attempt %d failed (%s) — reconnecting",
                            name, attempt + 1, e)
                await self._drop()
                await asyncio.sleep(min(2 ** attempt, 8))
        raise RuntimeError(f"Edna tool call '{name}' failed after retries: {last_exc}")

    async def ping(self) -> bool:
        """True if the session is alive (connects first if needed)."""
        try:
            await self.ensure_connected()
            await self.session.send_ping()
            return True
        except Exception as e:
            log.warning("heartbeat ping failed: %s", e)
            await self._drop()
            return False

    async def heartbeat_loop(self, interval_s: float = 60.0,
                             stop: asyncio.Event | None = None) -> None:
        """Background task: ping every interval to keep/detect session."""
        stop = stop or asyncio.Event()
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval_s)
                break  # stop requested
            except asyncio.TimeoutError:
                pass
            alive = await self.ping()
            log.info("heartbeat: %s", "session alive" if alive
                     else "session down (will reconnect on next call)")

    # -- LangChain agent integration ------------------------------------
    async def langchain_tools(self):
        """LangChain tools bound to the CURRENT session (fresh per turn,
        so a reconnected session is picked up automatically)."""
        from langchain_mcp_adapters.tools import load_mcp_tools
        await self.ensure_connected()
        return await load_mcp_tools(self.session)

    async def chat_stream(self, question: str, history: list | None = None):
        """Run one agent turn, yielding streamed answer text chunks.

        history: list of langchain messages (HumanMessage/AIMessage) from
        previous turns — pass the growing list for multi-turn continuity.
        """
        from langchain_core.messages import AIMessageChunk, HumanMessage
        from langchain_ollama import ChatOllama

        tools = await self.langchain_tools()
        model = ChatOllama(
            base_url=os.environ.get("OLLAMA_HOST", "http://localhost:11434"),
            model=os.environ.get("OLLAMA_MODEL", "qwen2.5:7b-instruct"),
            temperature=0,
        )
        try:
            from langchain.agents import create_agent
            agent = create_agent(model, tools, system_prompt=GROUNDING_PROMPT)
        except ImportError:
            from langgraph.prebuilt import create_react_agent
            agent = create_react_agent(model, tools, prompt=GROUNDING_PROMPT)

        messages = list(history or []) + [HumanMessage(content=question)]
        async for chunk, _meta in agent.astream(
                {"messages": messages}, stream_mode="messages"):
            if isinstance(chunk, AIMessageChunk) and chunk.content:
                if isinstance(chunk.content, str):
                    yield chunk.content
                else:
                    for block in chunk.content:
                        if isinstance(block, dict) and block.get("text"):
                            yield block["text"]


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


# -- standalone demo ------------------------------------------------------
async def demo(agent_mode: bool) -> None:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    edna = EdnaConnector()

    health = await edna.call("edna_health")
    print("health:", json.dumps(health)[:300])
    print("tools:", await edna.list_tool_names())

    res = await edna.call("search_corpus",
                          {"query": "GSM fabric weight hoodie", "top_k": 2})
    for row in res.get("results", [])[:2]:
        print(f"  [{row.get('similarity')}] {row.get('slug')} §{row.get('heading')}")

    # heartbeat keeps the session warm / detects drops early
    stop = asyncio.Event()
    hb = asyncio.create_task(edna.heartbeat_loop(interval_s=5, stop=stop))
    await asyncio.sleep(6)  # let at least one heartbeat fire

    # simulate an Edna restart: drop the session, next call must recover
    print("\nsimulating server restart (dropping session)...")
    await edna.force_reconnect()
    res2 = await edna.call("search_corpus",
                           {"query": "pattern ease allowance", "top_k": 1})
    print("after reconnect, top hit:",
          [(r.get("slug"), r.get("heading")) for r in res2.get("results", [])])
    stop.set()
    await hb

    if agent_mode:
        from langchain_core.messages import AIMessage, HumanMessage
        print("\ninteractive chat — type 'exit' to quit")
        history: list = []
        while True:
            question = await asyncio.to_thread(input, "you> ")
            if question.strip().lower() in {"exit", "quit"}:
                break
            answer = ""
            print("edna-agent: ", end="", flush=True)
            async for text in edna.chat_stream(question, history):
                answer += text
                print(text, end="", flush=True)
            print()
            history.append(HumanMessage(content=question))
            history.append(AIMessage(content=answer))

    await edna.close()
    print("\nconnector demo OK — session closed cleanly")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--agent", action="store_true",
                    help="after the checks, start an interactive streamed chat")
    args = ap.parse_args()
    asyncio.run(demo(args.agent))
