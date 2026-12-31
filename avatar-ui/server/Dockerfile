# Edna avatar backend — WebSocket server (edna_avatar_server.py) + rag/agent.py.
# Build context is the REPO ROOT (the server imports ../rag), see the
# "server" service in avatar-ui/docker-compose.yml; equivalently from
# the repo root:  docker build -f avatar-ui/server/Dockerfile .

FROM python:3.12-slim

# uv (Astral) instead of pip: pip's resolver backtracking on the
# torch/transformers stack made the first build take 10+ minutes; uv
# resolves + downloads the same set in a fraction of the time, and the
# cache mount below makes rebuilds near-instant.
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    UV_CACHE_DIR=/root/.cache/uv

# Tesseract binary for OCR of uploaded images (ingestion/visuals.run_ocr).
RUN --mount=type=cache,target=/var/cache/apt/archives,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    apt-get update && apt-get install -y --no-install-recommends tesseract-ocr

# CPU-only torch first: the default PyPI torch wheel bundles CUDA
# libraries and is several GB larger. Override when CPU wheels are not
# acceptable: --build-arg PYTORCH_INDEX_URL=https://pypi.org/simple
ARG PYTORCH_INDEX_URL=https://download.pytorch.org/whl/cpu
COPY avatar-ui/server/requirements.txt ./req-server.txt
COPY rag/requirements.txt ./req-rag.txt
COPY mcp_server/requirements.txt ./req-mcp.txt
COPY ingestion/requirements.txt ./req-ingestion.txt
RUN --mount=type=cache,target=/root/.cache/uv \
    uv pip install --system --break-system-packages --index-url "${PYTORCH_INDEX_URL}" torch \
 && uv pip install --system --break-system-packages \
      -r req-server.txt -r req-rag.txt -r req-mcp.txt -r req-ingestion.txt

COPY rag/ ./rag/
COPY avatar-ui/server/ ./avatar-ui/server/
COPY mcp_server/ ./mcp_server/
# Corpus markdown: lets chunker.py/load_documents.py run inside the
# container (docker compose run server bash -c "...load_documents...").
COPY garment-knowledge/ ./garment-knowledge/
# Full ingestion package (avatar image analysis uses visuals.py; the MCP
# server's ingest tool runs ingestion/ingest.py as a subprocess):
COPY ingestion/ ./ingestion/

EXPOSE 8765 8766
HEALTHCHECK --interval=10s --timeout=5s --retries=6 \
    CMD python -c "import socket; socket.create_connection(('127.0.0.1', 8765), 2).close()"

CMD ["python", "avatar-ui/server/edna_avatar_server.py", "--host", "0.0.0.0", "--port", "8765"]
