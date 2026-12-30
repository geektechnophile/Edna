#!/usr/bin/env python3
"""Edna avatar backend — WebSocket server for the avatar UI in avatar-ui/.

Speaks the v1 contract in avatar-ui/docs/BACKEND_CONTRACT.md
(in: hello / userText / userSpeechStart / userSpeechEnd / cancel /
playback / clearData — out: session / conversation / transcript /
speech / replyEnd / error) and answers through the Edna RAG agent
(rag/agent.py: BGE-M3 retrieval over Supabase pgvector + Ollama,
doc-09 enterprise-fashion-architect persona).

    pip install -r avatar-ui/server/requirements.txt
    SUPABASE_DB_URL=... python avatar-ui/server/edna_avatar_server.py
    # UI (separate terminal): cd avatar-ui && npm install && npm run dev
    # The Vite dev server proxies /avatar-ws to this process (port 8765).

Speech input is transcribed in the browser (src/platform/WebSpeech.ts)
and arrives here as userText. Speech segments carry audioUrl=null for
now (captions + mime); set a Piper TTS voice later without changing
the UI — see avatar-ui/README.md.
"""
import argparse
import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "rag"))

PROTOCOL_VERSION = 1
WORDS_PER_SECOND = 2.6            # ~156 wpm spoken estimate for timings
DEFAULT_MAX_SPEECH_CHARS = 1400   # spoken cap; the full text stays in chat
FALLBACK_UNHEARD = ("I didn't catch any speech there. You can type your "
                    "question below, or hold the microphone button and speak.")


def clean_for_speech(text: str) -> str:
    """Strip Markdown/URLs so the answer reads sensibly as captions/speech."""
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)       # [label](url) -> label
    s = re.sub(r"https?://\S+", "", s)                       # bare URLs are noise aloud
    s = s.replace("**", "").replace("__", "").replace("`", "")
    s = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", s)              # headings
    s = re.sub(r"(?m)^\s*[-*+]\s+", "", s)                   # bullets
    s = s.replace("|", ", ")                                 # tables -> commas (rough)
    return re.sub(r"\s+", " ", s).strip()


_ABBREV = re.compile(r"\b(Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|vs|approx)\.\s", re.I)


def split_sentences(text: str) -> list:
    # Protect common abbreviations ("Mr. Aldrich") from the sentence split.
    protected = _ABBREV.sub(r"\1<•>", text.strip())
    parts = [p.strip() for p in re.split(r"(?<=[.!?।])\s+|\n\s*\n", protected) if p.strip()]
    return [s for s in (clean_for_speech(p.replace("<•>", ". ")) for p in parts) if s]


def build_segments(answer: str, reply_id: str,
                   max_chars: int = DEFAULT_MAX_SPEECH_CHARS) -> list:
    """One protocol `speech` payload per sentence, with estimated timings."""
    sentences = split_sentences(answer)
    kept, total = [], 0
    for s in sentences:
        if kept and total + len(s) > max_chars:
            break
        kept.append(s)
        total += len(s) + 1
    if not kept:
        kept = [clean_for_speech(answer)[:max_chars] or FALLBACK_UNHEARD]
    if len(kept) < len(sentences):
        kept.append("The full answer with tables is in the chat text above.")
    segments = []
    for i, text in enumerate(kept):
        words = text.split()
        duration = max(0.9, len(words) / WORDS_PER_SECOND)
        timing, t = [], 0.0
        total_chars = max(1, sum(len(w) + 1 for w in words))
        for w in words:
            span = duration * (len(w) + 1) / total_chars
            timing.append([w, round(t, 3), round(t + span, 3)])
            t += span
        seg = {"replyId": reply_id, "index": i, "text": text, "audioUrl": None,
               "duration": round(duration, 3), "visemes": [], "words": timing,
               "emotion": "neutral", "intensity": 0.4}
        if i == 0:
            seg["gesture"] = {"name": "explain", "word": 0}
        segments.append(seg)
    return segments


def _answer_question(question: str) -> dict:
    import agent as edna_agent  # rag/agent.py; lazy: keeps server start light
    return edna_agent.answer_question(
        question, k=int(os.environ.get("EDNA_RAG_K", "6")))


def _unavailable_text(exc: BaseException) -> str:
    reason = (str(exc).splitlines() or [exc.__class__.__name__])[0][:160]
    reason = re.sub(r"postgres(?:ql)?://\S+", "[database url hidden]", reason)
    return ("I'm Edna, your garment-knowledge assistant, but I can't reach the "
            f"corpus right now ({reason}). On the home machine this needs "
            "SUPABASE_DB_URL set, the corpus chunks loaded, and Ollama running. "
            "The corpus documents are in the repository meanwhile — please try "
            "again once the backend is connected.")


class Connection:
    def __init__(self, ws, token: str):
        self.ws = ws
        self.token = token
        self.session_id = "edna-" + format(int(time.time() * 1000), "x")
        self.seq = 0
        self.reply_no = 0
        self.generation = 0          # bumped on cancel/new question
        self.tasks = set()
        self.greeted = False

    async def send(self, type_: str, payload: dict):
        self.seq += 1
        msg = {"v": PROTOCOL_VERSION, "sessionId": self.session_id,
               "seq": self.seq, "ts": int(time.time() * 1000),
               "type": type_, "payload": payload}
        try:
            await self.ws.send(json.dumps(msg, ensure_ascii=False))
        except Exception:
            pass  # socket gone; the read loop will end

    async def _speak(self, text: str, generation: int):
        if generation != self.generation:
            return
        self.reply_no += 1
        reply_id = f"r{self.reply_no}"
        for seg in build_segments(text, reply_id):
            if generation != self.generation:   # cancelled mid-reply
                return
            await self.send("speech", seg)
            await asyncio.sleep(0.12)
        await self.send("replyEnd", {"replyId": reply_id, "cancelled": False})

    def _spawn(self, coro):
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _answer(self, question: str, generation: int):
        await self.send("conversation", {"state": "thinking"})
        try:
            text = (await asyncio.to_thread(_answer_question, question))["answer"]
        except Exception as e:  # corpus/model down: say so, don't die
            print(f"[edna-avatar] answer failed: {e!r}", file=sys.stderr, flush=True)
            text = _unavailable_text(e)
        await self._speak(text, generation)

    async def handle(self, raw) -> bool:
        """Returns False when the connection should be closed."""
        try:
            cmd = json.loads(raw)
        except Exception:
            return True
        type_ = cmd.get("type")
        if type_ == "hello":
            if self.token and cmd.get("token", "") != self.token:
                await self.ws.close(code=1008, reason="bad token")
                return False
            self.greeted = True
            await self.send("session", {
                "conversation": "idle", "posture": "standing",
                "emotion": "neutral", "brain": "Edna corpus · BGE-M3 + Ollama"})
        elif type_ == "userText":
            question = str(cmd.get("text", "")).strip()
            if question:
                self.generation += 1
                self._spawn(self._answer(question, self.generation))
        elif type_ == "userSpeechStart":
            await self.send("conversation", {"state": "listening"})
        elif type_ == "userSpeechEnd":
            # Browser STT normally converts speech to userText before this;
            # reaching here means nothing final was transcribed.
            self.generation += 1
            self._spawn(self._speak(FALLBACK_UNHEARD, self.generation))
        elif type_ == "cancel":
            self.generation += 1
            if self.reply_no:
                await self.send("replyEnd", {
                    "replyId": f"r{self.reply_no}", "cancelled": True})
        elif type_ == "clearData":
            self.generation += 1
        # playback: informational only
        return True


async def handle_ws(ws):
    conn = Connection(ws, os.environ.get("EDNA_AVATAR_TOKEN", ""))
    try:
        async for raw in ws:
            if not await conn.handle(raw):
                break
    except Exception:
        pass  # client went away mid-reply etc.


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--host", default=os.environ.get("EDNA_AVATAR_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int,
                    default=int(os.environ.get("EDNA_AVATAR_PORT", "8765")))
    args = ap.parse_args()
    from websockets.asyncio.server import serve  # lazy: unit tests stay stdlib-only

    async def runner():
        async with serve(handle_ws, args.host, args.port):
            print(f"[edna-avatar] listening on ws://{args.host}:{args.port}/avatar "
                  "(Ctrl+C to stop)", file=sys.stderr, flush=True)
            await asyncio.Future()  # serve until interrupted

    asyncio.run(runner())


if __name__ == "__main__":
    main()
