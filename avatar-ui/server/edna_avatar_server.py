#!/usr/bin/env python3
"""Edna avatar backend — WebSocket server for the avatar UI in avatar-ui/.

Speaks the v1 contract in avatar-ui/docs/BACKEND_CONTRACT.md
(in: hello / userText / userSpeechStart / userSpeechEnd / cancel /
playback / clearData / userImage — out: session / conversation /
transcript / speech / replyEnd / error) and answers through the Edna
RAG agent (rag/agent.py: BGE-M3 retrieval over Supabase pgvector +
Ollama, doc-09 enterprise-fashion-architect persona).

    pip install -r avatar-ui/server/requirements.txt
    SUPABASE_DB_URL=... python avatar-ui/server/edna_avatar_server.py
    # UI (separate terminal): cd avatar-ui && npm install && npm run dev
    # The Vite dev server proxies /avatar-ws here (port 8765) and
    # /audio to the tiny static server below (port 8766); in Docker,
    # nginx does both (see avatar-ui/nginx.conf).

Voice output: each reply sentence is synthesised with Edge neural TTS
(en-IN-Neerja / te-IN-ShrutiPrabhu by default; EDNA_TTS=off disables,
EDNA_TTS_VOICE_EN/TE override) and served from the audio port with
real word timings. Any TTS failure degrades that sentence to
captions-only (audioUrl=null) — text answers never break. Note Edge
TTS sends the reply text to Microsoft's speech service.

Image uploads (userImage): the image is OCR'd (Tesseract via
ingestion/visuals.run_ocr), embedded with CLIP and matched against
garment_knowledge_visual_assets, combined with normal corpus text
retrieval, and answered by the same Ollama persona. Uploads are
analysed ephemerally — not stored.
"""
import argparse
import asyncio
import base64
import json
import os
import re
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "rag"))
sys.path.insert(0, str(ROOT / "ingestion"))  # visuals.py for OCR/CLIP on uploads

PROTOCOL_VERSION = 1
WORDS_PER_SECOND = 2.6            # ~156 wpm spoken estimate for timings
DEFAULT_MAX_SPEECH_CHARS = 1400   # spoken cap; the full text stays in chat
MAX_IMAGE_BYTES = 8 * 1024 * 1024
IMAGE_MIMES = ("image/jpeg", "image/jpg", "image/png", "image/webp", "image/gif")
FALLBACK_UNHEARD = ("I didn't catch any speech there. You can type your "
                    "question below, or hold the microphone button and speak.")
AUDIO_DIR = Path(os.environ.get("EDNA_AUDIO_DIR",
                                str(Path(tempfile.gettempdir()) / "edna-tts")))
AUDIO_DIR.mkdir(parents=True, exist_ok=True)


def clean_for_speech(text: str) -> str:
    """Strip Markdown/URLs so the answer reads sensibly as captions/speech."""
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)       # [label](url) -> label
    s = re.sub(r"https?://\S+", "", s)                       # bare URLs are noise aloud
    s = s.replace("**", "").replace("__", "").replace("`", "")
    s = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", s)              # headings
    s = re.sub(r"(?m)^\s*[-*+]\s+", "", s)                   # bullets
    s = re.sub(r"(?m)^\s*\|[\s:|-]*\|\s*$", "", s)           # markdown table separator rows
    s = s.replace("|", ", ")                                 # tables -> commas (rough)
    return re.sub(r"\s+", " ", s).strip()


_ABBREV = re.compile(r"\b(Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|vs|approx)\.\s", re.I)


def split_sentences(text: str) -> list:
    # Protect common abbreviations ("Mr. Aldrich") from the sentence split.
    protected = _ABBREV.sub(r"\1<•>", text.strip())
    parts = [p.strip() for p in re.split(r"(?<=[.!?।])\s+|\n\s*\n", protected) if p.strip()]
    return [s for s in (clean_for_speech(p.replace("<•>", ". ")) for p in parts) if s]


def segment_for_sentence(text: str, reply_id: str, index: int) -> dict:
    words = text.split()
    duration = max(0.9, len(words) / WORDS_PER_SECOND)
    timing, t = [], 0.0
    total_chars = max(1, sum(len(w) + 1 for w in words))
    for w in words:
        span = duration * (len(w) + 1) / total_chars
        timing.append([w, round(t, 3), round(t + span, 3)])
        t += span
    seg = {"replyId": reply_id, "index": index, "text": text, "audioUrl": None,
           "duration": round(duration, 3), "visemes": [], "words": timing,
           "emotion": "neutral", "intensity": 0.4}
    if index == 0:
        seg["gesture"] = {"name": "explain", "word": 0}
    return seg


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
    return [segment_for_sentence(s, reply_id, i) for i, s in enumerate(kept)]


def _unavailable_text(exc: BaseException) -> str:
    reason = (str(exc).splitlines() or [exc.__class__.__name__])[0][:160]
    reason = re.sub(r"postgres(?:ql)?://\S+", "[database url hidden]", reason)
    return ("I'm Edna, your garment-knowledge assistant, but I can't reach the "
            f"corpus right now ({reason}). On the home machine this needs "
            "SUPABASE_DB_URL set, the corpus chunks loaded, and Ollama running. "
            "The corpus documents are in the repository meanwhile — please try "
            "again once the backend is connected.")


# ── voice output (Edge neural TTS) + tiny static audio server ─────────

def _tts_enabled() -> bool:
    return os.environ.get("EDNA_TTS", "edge").strip().lower() not in ("", "off", "none", "0")


def _voice_for(lang: str) -> str:
    if lang == "te":
        return os.environ.get("EDNA_TTS_VOICE_TE", "te-IN-ShrutiPrabhuNeural")
    return os.environ.get("EDNA_TTS_VOICE_EN", "en-IN-NeerjaNeural")


def _prune_audio():
    try:
        files = sorted(AUDIO_DIR.glob("*.mp3"), key=lambda p: p.stat().st_mtime)
        for p in files[:-300]:
            p.unlink(missing_ok=True)
    except Exception:
        pass


async def _synthesize(text: str, lang: str, filename: str):
    """Edge TTS one sentence -> (filename, duration_s, real word timings).

    Returns None on any failure (caller keeps captions-only segment).
    """
    if not _tts_enabled():
        return None
    try:
        import edge_tts
        path = AUDIO_DIR / filename
        words, last_end = [], 0.0
        with open(path, "wb") as f:
            async for chunk in edge_tts.Communicate(text, _voice_for(lang)).stream():
                if chunk["type"] == "audio":
                    f.write(chunk["data"])
                elif chunk["type"] == "WordBoundary":
                    off = chunk["offset"] / 10_000_000
                    end = off + chunk["duration"] / 10_000_000
                    words.append([chunk["text"], round(off, 3), round(end, 3)])
                    last_end = max(last_end, end)
        if not path.is_file() or path.stat().st_size == 0:
            return None
        _prune_audio()
        duration = last_end or max(0.9, len(text.split()) / WORDS_PER_SECOND)
        return filename, round(duration, 3), words
    except Exception as e:
        print(f"[edna-avatar] tts failed ({e!r}) — captions only for this sentence",
              file=sys.stderr, flush=True)
        return None


class _AudioHandler(BaseHTTPRequestHandler):
    """Serves generated reply audio under /audio/<file>.mp3 (read-only)."""

    def do_GET(self):
        name = Path(self.path.split("?")[0]).name
        path = AUDIO_DIR / name
        if self.path.split("?")[0].startswith("/audio/") and name.endswith(".mp3") \
                and path.is_file():
            data = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "public, max-age=3600")
            self.end_headers()
            self.wfile.write(data)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args):
        pass


def start_audio_server(host: str, port: int):
    try:
        httpd = ThreadingHTTPServer((host, port), _AudioHandler)
    except OSError as e:
        print(f"[edna-avatar] audio server on :{port} unavailable ({e!r}) — "
              "replies will be captions-only", file=sys.stderr, flush=True)
        return None
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    print(f"[edna-avatar] audio on http://{host}:{port}/audio/", file=sys.stderr, flush=True)
    return httpd


# ── corpus Q&A + image analysis ────────────────────────────────────────

def _answer_question(question: str) -> dict:
    import agent as edna_agent  # rag/agent.py; lazy: keeps server start light
    return edna_agent.answer_question(
        question, k=int(os.environ.get("EDNA_RAG_K", "6")))


def decode_image(payload) -> bytes:
    """Validate/decode a userImage payload -> raw bytes (ValueError if bad)."""
    if not isinstance(payload, dict):
        raise ValueError("no image was attached")
    mime = str(payload.get("mime", "")).lower()
    if mime not in IMAGE_MIMES:
        raise ValueError(f"unsupported image type '{mime or 'unknown'}' — "
                         "please upload a JPG, PNG, WebP or GIF")
    try:
        data = base64.b64decode(payload.get("base64", ""))
    except Exception:
        raise ValueError("the image data could not be decoded")
    if not data:
        raise ValueError("the attached image is empty")
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("the image is larger than 8 MB — please use a smaller one")
    return data


IMAGE_GROUNDING_INSTRUCTION = (
    "Answer ONLY from the evidence above. Do not invent measurements, sizes, "
    "pattern pieces, components or validation verdicts that are not in the "
    "evidence. If something is not visible or not verifiable from this image, "
    "say so plainly and state what would be needed to check it (for example a "
    "scale reference, a flat-lay photo straight-on, legible annotations, or "
    "the DXF/SVG vector file for true geometric validation). When citing a "
    "similar corpus image, quote its similarity score and treat scores below "
    "~0.6 as weak/unverified matches, not identifications.")


def _format_neighbours(rows: list) -> str:
    lines = ["Most similar corpus images (CLIP cosine similarity; "
             "below ~0.6 is a weak, unverified match):"]
    for kind, fname, otext, caption, sim in rows:
        desc = (otext or caption or "").strip().replace("\n", " ")[:220]
        lines.append(f"- {fname or kind} (similarity {sim:.2f}) {desc}".strip())
    if rows and max(r[4] for r in rows) < 0.6:
        lines.append("(No close corpus match found — best similarity is low.)")
    return "\n".join(lines)


def _build_evidence(vlm_desc: str, ocr_text: str, neighbour_rows: list,
                    corpus_ctx: str) -> str:
    """Labelled evidence block(s) for an image answer. Pure (unit-tested)."""
    blocks = []
    if vlm_desc:
        blocks.append("Visual description (vision model looking at the image):\n"
                      + vlm_desc.strip()[:3000])
    if ocr_text:
        blocks.append("Text read from the image (OCR):\n" + ocr_text.strip()[:2500])
    if neighbour_rows:
        blocks.append(_format_neighbours(neighbour_rows))
    if corpus_ctx:
        blocks.append("Retrieved corpus context:\n" + corpus_ctx)
    return "\n\n".join(blocks)


def _vision_describe(data: bytes, question: str = "") -> str:
    """Describe ONLY what's visible, via an Ollama vision model.

    Returns '' when disabled (EDNA_VISION_MODEL=off) or unavailable
    (model not pulled, Ollama down) — caller then relies on OCR+CLIP
    evidence under the same grounding instruction.
    """
    model = os.environ.get("EDNA_VISION_MODEL", "llava").strip()
    if model.lower() in ("", "off", "none", "0"):
        return ""
    host = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
    prompt = ("Inspect this garment/pattern image for a senior pattern maker. "
              "Describe ONLY what is visibly present: the garment or pattern "
              "pieces shown; every label, number, dimension annotation and "
              "other text exactly as written; visible construction lines "
              "(cut lines, fold/grainlines, seam-allowance lines, stitch "
              "lines, notches, closures, elastic channels). Judge proportions "
              "only qualitatively. Do NOT invent measurements, sizes or "
              "features that are not visible. If detail is unclear, cropped "
              "or illegible, say so explicitly. Finish with one line "
              "starting 'Uncertainty:' listing what cannot be determined "
              "from this image.")
    if question:
        prompt += (f"\nThe user's question is: {question}\nMake sure your "
                   "description covers everything relevant to it.")
    body = json.dumps({
        "model": model, "stream": False, "options": {"temperature": 0.2},
        "messages": [{"role": "user", "content": prompt,
                      "images": [base64.b64encode(data).decode()]}],
    }).encode()
    req = urllib.request.Request(host + "/api/chat", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=600) as resp:
            return (json.loads(resp.read())["message"]["content"] or "").strip()
    except Exception as e:
        print(f"[edna-avatar] vision model '{model}' unavailable ({e!r}) — "
              f"continuing without image description (pull it with: "
              f"ollama pull {model})", file=sys.stderr, flush=True)
        return ""


def _visual_neighbours(data: bytes, clip_vec: list) -> list:
    """Nearest corpus visual assets by CLIP cosine (best-effort)."""
    import psycopg2
    url = os.environ["SUPABASE_DB_URL"]
    lit = "[" + ",".join(f"{x:.6f}" for x in clip_vec) + "]"
    conn = psycopg2.connect(url)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT source_kind, source_filename, ocr_text, caption,
                          1 - (embedding <=> %s::vector) AS sim
                     FROM garment_knowledge_visual_assets
                    WHERE embedding IS NOT NULL
                    ORDER BY embedding <=> %s::vector
                    LIMIT 5""", (lit, lit))
            return cur.fetchall()
    finally:
        conn.close()


def _analyze_image_sync(data: bytes, question: str):
    """Vision description + OCR + CLIP neighbours + corpus retrieval.

    Two-stage: a vision model first describes ONLY what is visible in
    the image; the persona LLM then answers from the labelled evidence
    under a strict no-invention instruction. (Answering from
    OCR+neighbours alone made the text model hallucinate validations
    and measurements.) Runs in a worker thread; raises RuntimeError
    when the corpus is unavailable, individual vision steps degrade
    to whichever succeed.
    """
    if not os.environ.get("SUPABASE_DB_URL"):
        raise RuntimeError("SUPABASE_DB_URL is not set (Supabase -> Settings -> "
                           "Database -> connection string)")
    try:
        import agent as A
    except Exception as e:
        raise RuntimeError(f"corpus agent unavailable: {e}")
    lang = A.detect_lang(question or "")

    vlm_desc = _vision_describe(data, question or "")

    ocr_text = ""
    try:  # OCR (needs tesseract binary / easyocr; skipped gracefully)
        import visuals as VX
        ocr = VX.run_ocr(data, VX.VisualOptions())
        ocr_text = (ocr.get("text") or "").strip()
    except Exception as e:
        print(f"[edna-avatar] image OCR unavailable: {e!r}", file=sys.stderr, flush=True)

    neighbour_rows = []
    try:  # CLIP nearest neighbours in the visual corpus, if indexed
        import visuals as VX
        vec = VX.VisionEmbedder().embed(data)
        if vec:
            neighbour_rows = _visual_neighbours(data, vec)
    except Exception as e:
        print(f"[edna-avatar] image CLIP search unavailable: {e!r}",
              file=sys.stderr, flush=True)

    combined = " ".join(p for p in [(question or "").strip(), vlm_desc[:500],
                                     ocr_text[:400]] if p) \
        or "garment image analysis"
    rows, lang = A.retrieve_rows(combined, lang=lang,
                                  k=int(os.environ.get("EDNA_RAG_K", "6")))
    corpus_ctx = A.format_context(rows)[0] if rows else ""
    evidence = _build_evidence(vlm_desc, ocr_text, neighbour_rows, corpus_ctx)
    if not evidence:
        raise RuntimeError("no image description, readable text or matching "
                           "corpus context was found for that image")
    q = (question or "").strip() or (
        "Analyse this image: describe what it shows — garment, pattern "
        "pieces, labels or measurements — and relate it to the corpus guidance.")
    return A.ollama_chat(f"{q}\n\n{IMAGE_GROUNDING_INSTRUCTION}", evidence), lang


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

    async def _speak(self, text: str, generation: int, lang: str = "en"):
        if generation != self.generation:
            return
        self.reply_no += 1
        reply_id = f"r{self.reply_no}"
        for seg in build_segments(text, reply_id):
            if generation != self.generation:   # cancelled mid-reply
                return
            try:
                synth = await asyncio.wait_for(
                    _synthesize(seg["text"], lang,
                                f"{reply_id}-{seg['index']}.mp3"), timeout=25)
            except Exception:
                synth = None
            if generation != self.generation:
                return
            if synth:
                name, duration, words = synth
                seg["audioUrl"] = f"/audio/{name}"
                seg["duration"] = duration
                if words:
                    seg["words"] = words
            await self.send("speech", seg)
            await asyncio.sleep(0.12)
        await self.send("replyEnd", {"replyId": reply_id, "cancelled": False})

    def _spawn(self, coro):
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _answer(self, question: str, generation: int):
        await self.send("conversation", {"state": "thinking"})
        lang = "en"
        try:
            result = await asyncio.to_thread(_answer_question, question)
            text, lang = result["answer"], result.get("lang", "en")
        except Exception as e:  # corpus/model down: say so, don't die
            print(f"[edna-avatar] answer failed: {e!r}", file=sys.stderr, flush=True)
            text = _unavailable_text(e)
        await self._speak(text, generation, lang)

    async def _answer_image(self, payload, question: str, generation: int):
        await self.send("conversation", {"state": "thinking"})
        lang = "te" if re.search(r"[ఀ-౿]", question or "") else "en"
        try:
            data = decode_image(payload)
        except ValueError as e:
            await self._speak(f"I couldn't read that image: {e}.", generation, lang)
            return
        try:
            text, lang = await asyncio.to_thread(_analyze_image_sync, data, question)
        except Exception as e:
            print(f"[edna-avatar] image analysis failed: {e!r}",
                  file=sys.stderr, flush=True)
            text = _unavailable_text(e)
        await self._speak(text, generation, lang)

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
        elif type_ == "userImage":
            self.generation += 1
            self._spawn(self._answer_image(
                cmd.get("image"), str(cmd.get("text", "")), self.generation))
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
    ap.add_argument("--audio-port", type=int,
                    default=int(os.environ.get("EDNA_AUDIO_PORT", "8766")))
    args = ap.parse_args()
    from websockets.asyncio.server import serve  # lazy: unit tests stay stdlib-only

    start_audio_server(args.host, args.audio_port)

    async def runner():
        async with serve(handle_ws, args.host, args.port):
            print(f"[edna-avatar] listening on ws://{args.host}:{args.port}/avatar "
                  "(Ctrl+C to stop)", file=sys.stderr, flush=True)
            await asyncio.Future()  # serve until interrupted

    asyncio.run(runner())


if __name__ == "__main__":
    main()
