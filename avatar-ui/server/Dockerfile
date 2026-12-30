# Edna avatar backend — WebSocket server (edna_avatar_server.py) + rag/agent.py.
# Build context is the REPO ROOT (the server imports ../rag), see the
# "server" service in avatar-ui/docker-compose.yml; equivalently from
# the repo root:  docker build -f avatar-ui/server/Dockerfile .

FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Tesseract binary for OCR of uploaded images (ingestion/visuals.run_ocr).
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr \
 && rm -rf /var/lib/apt/lists/*

# CPU-only torch first: the default PyPI torch wheel bundles CUDA
# libraries and is several GB larger. Override when CPU wheels are not
# acceptable: --build-arg PYTORCH_INDEX_URL=https://pypi.org/simple
ARG PYTORCH_INDEX_URL=https://download.pytorch.org/whl/cpu
COPY avatar-ui/server/requirements.txt ./req-server.txt
COPY rag/requirements.txt ./req-rag.txt
RUN pip install --index-url ${PYTORCH_INDEX_URL} torch \
 && pip install -r req-server.txt -r req-rag.txt

COPY rag/ ./rag/
COPY avatar-ui/server/ ./avatar-ui/server/
# Image-upload analysis reuses the ingestion visual layer (OCR + CLIP):
COPY ingestion/visuals.py ingestion/geometry.py ingestion/geometry_dxf.py ./ingestion/

EXPOSE 8765
HEALTHCHECK --interval=10s --timeout=5s --retries=6 \
    CMD python -c "import socket; socket.create_connection(('127.0.0.1', 8765), 2).close()"

CMD ["python", "avatar-ui/server/edna_avatar_server.py", "--host", "0.0.0.0", "--port", "8765"]
