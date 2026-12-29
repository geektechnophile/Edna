# Edna

An experimental fashion-design AI workspace: two expressive 3D avatar frontends, a
bilingual garment-development knowledge corpus, and a local agentic RAG stack that
answers questions grounded in that corpus.

The components are independent — the avatar UIs currently ship with a hardcoded
demo backend and a ready-to-wire WebSocket adapter, and the RAG agent runs from the
command line — but they share one idea: a fashion assistant you can talk to, backed
by citation-grounded garment knowledge.

```
garment-knowledge/ (EN + TE markdown)  →  rag/ (chunk → embed → pgvector → Ollama)
                                                        ↓
                                       cited answers by ONE enterprise
                                       fashion architect persona (doc 09)

genie-avatar/  ┐
               ├─  avatar event protocol v1  →  hardcoded demo or WebSocket backend
jarvis-avatar/ ┘
```

## Repository layout

| Path | What it is | Docs |
|---|---|---|
| `genie-avatar/` | Talking smoke genie built from `assets/source/fit_me_mascot.png`. Next.js 16 (static export), React 19, Zustand, Three.js WebGPU with WebGL 2 fallback, React Three Fiber, GSAP ScrollTrigger, Lenis. | [genie-avatar/README.md](genie-avatar/README.md) |
| `jarvis-avatar/` | Animated 3D character UI (Jinx) for desktop, phone and watch layouts. React 19, Vite 8, Three.js. Includes a Python character/motion build toolchain. | [jarvis-avatar/README.md](jarvis-avatar/README.md) |
| `garment-knowledge/` | 10 core garment-development documents in English (`en/`) and Telugu (`te/`) — 20 files total — plus the enterprise fashion architect persona playbook (`09`) and RAG integration notes. | [garment-knowledge/README.md](garment-knowledge/README.md), [RAG-INTEGRATION-NOTES.md](garment-knowledge/RAG-INTEGRATION-NOTES.md) |
| `rag/` | Offline-capable local RAG runtime: chunker, BGE-M3 embedder, Supabase/pgvector loaders, document loader, and an Ollama-backed agent. | [rag/README.md](rag/README.md) |
| `assets/` | Source artwork (`Depth Map.png`, `Tileable Curl.png`, `Whimsical Blue Smoke Genie.png`) and the `fitme_mascot_3d_reconstruction_spec.html` reconstruction spec. | — |

## Quick start

### Genie avatar (port 4180)

Requires Node ≥ 20.9. WebGPU/microphone access needs HTTPS or localhost; `?gpu=webgl2` forces the WebGL 2 backend.

```bash
cd genie-avatar
npm install
npm run dev          # http://localhost:4180
npm run build        # static export in out/, with offline service worker
npm start            # serves out/
npm test             # 34 Vitest tests
npm run typecheck
```

### Jinx avatar

```bash
cd jarvis-avatar
npm install
npm run dev          # Vite dev server
npm run build        # production build in dist/
npm run preview
npm test             # 32 Vitest tests
```

Routes: `/` (desktop/phone by viewport), `/?view=watch`, `/devices.html` (phone + watch side by side), `/?dev` (dev/test builds only: rig sliders, gestures, failure buttons, FPS), `/?flat` (no-3D fallback). Browser acceptance test: `npm run build:test`, `npx vite preview --port 4173`, `python3 tests/acceptance.py`.

### Garment knowledge + local RAG agent

Requires Python 3.10+, Ollama with a pulled model (default `qwen2.5:7b-instruct`, recommended for Telugu), and a Supabase Postgres database with `pgvector` and `pg_trgm`. See [rag/README.md](rag/README.md) for cloud vs. local Supabase setup, including the WSL2 port fix.

```bash
cd rag
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt          # sentence-transformers, psycopg2-binary

# Apply rag/schema.sql in the Supabase SQL Editor or via psql -f rag/schema.sql
export SUPABASE_DB_URL="postgresql://postgres.<ref>:<PASSWORD>@<host>:5432/postgres"
python load_documents.py                 # local DB only; cloud project is pre-populated
python chunker.py                        # 184 chunks (92 EN + 92 TE) → chunks.jsonl
python embedder.py                       # BAAI/bge-m3, 1024-dim → embeddings.jsonl
python load_chunks.py                    # upsert into garment_knowledge_chunks

ollama serve
python agent.py "Which GSM should I use for a hoodie and what does it cost?"
python agent.py "హుడీకి ఏ GSM వాడాలి మరియు ఖర్చు ఎంత?"   # auto-detects Telugu
```

Optional env vars: `OLLAMA_MODEL` (`qwen2.5:7b-instruct`), `OLLAMA_HOST`
(`http://localhost:11434`). Generated `chunks.jsonl` / `embeddings.jsonl` are
gitignored.

## Shared avatar backend contract

Both avatars implement the same versioned JSON event protocol (`PROTOCOL_VERSION = 1`)
defined in `src/core/protocol.ts` and documented in
[genie-avatar/docs/BACKEND_CONTRACT.md](genie-avatar/docs/BACKEND_CONTRACT.md) and
[jarvis-avatar/docs/BACKEND_CONTRACT.md](jarvis-avatar/docs/BACKEND_CONTRACT.md).
Each app has `src/core` (graphics-free state machine, animation engine, visemes and
controller), `src/backend` (`HardcodedBackend` + `WebSocketBackend`), `src/render` or
`src/gl`, `src/platform` (audio, microphone), and `src/ui`.

To connect a real backend, edit `public/config.json` (or the built `out/config.json`
/ `dist/config.json`, no rebuild needed):

```json
{ "backend": "websocket", "url": "ws://127.0.0.1:8765/avatar", "token": "...", "assistantName": "Genie" }
```

Server events carry `session`, `conversation`, `transcript`, `speech` (audio URL,
duration, viseme/word timings, emotion, gesture), `replyEnd`, `emotion`, `gesture`,
`posture`, and `error`; client commands carry `userText`, `userSpeechStart`,
`userSpeechEnd`, `cancel`, `playback`, and `clearData`. Both avatars also include an
offline check (`npm run check:offline`) and third-party notices
(`THIRD_PARTY_NOTICES.md`).

## Knowledge corpus & RAG pipeline

```
question → BAAI/bge-m3 embed → pgvector search in garment_knowledge_chunks
         (language-filtered; widens to other language below 0.35 similarity,
          then pg_trgm keyword fallback)
         → doc-09 architect persona prompt → local Ollama LLM → cited answer
```

- **Corpus:** 10 topic documents (`01` design brief → `08` costing, `09` enterprise
  solution architect persona, `10` fashion design process) × 2 languages (English,
  Telugu). Each file ends with a `Sources` section of citation URLs.
- **Chunking:** splits on `##` headings, keeps markdown tables atomic, targets ~2,400
  chars per chunk, and prefixes `[doc: <slug> | section: <heading> | lang: <en|te>]`.
- **Storage:** `garment_knowledge_documents` (source rows, mirrored to a Google Drive
  folder "Garment Knowledge Corpus") and `garment_knowledge_chunks` (1024-dim
  pgvector embeddings with `document_id` foreign key). RLS is enabled with no public
  policies; the agent connects via `SUPABASE_DB_URL`.
- **Persona:** one enterprise fashion architect who announces the active role, cites
  `(doc <slug> §<section>)`, quotes formulas with worked examples, offers
  cost/lead-time/quality trade-offs, and refuses to fabricate standards or numbers.
- **Sync protocol:** edit `garment-knowledge/` → re-run
  `chunker.py` → `embedder.py` → `load_documents.py` / `load_chunks.py` → mirror to
  Drive + Supabase (see `garment-knowledge/RAG-INTEGRATION-NOTES.md` §6).

## Notes and limitations

- The two avatar UIs are visually distinct demos; neither is wired to the RAG agent yet,
  and the demo backend answers fixed lines rather than recognising speech.
- Phone/watch native shells, cloth simulation, and some character details are
  not finished in `jarvis-avatar` — see its README's "Known limits" section, including the
  intellectual-property note about the character's likeness before any public release.
- For corpus scope (starter tier; no sustainability standards, sizing systems,
  printing/embroidery, or compliance law), see `garment-knowledge/README.md`.
