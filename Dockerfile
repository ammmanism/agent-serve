# syntax=docker/dockerfile:1
# Slim multi-stage image for agent-serve (demo UI + MCP server + mock workers).
# Build:  docker build -t agent-serve .
# Run:    docker run --rm -p 8080:8080 agent-serve   # non-root, healthchecked

FROM python:3.12-slim AS builder

RUN pip install --no-cache-dir uv

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
# Frozen install from the committed lockfile. No --extra dev (no pytest et
# al.), but the dev dependency-group stays: agent_serve.backends imports
# aiohttp at package import time, so the image needs it at runtime.
RUN uv sync --frozen --no-install-project

COPY agent_serve ./agent_serve
COPY src ./src
COPY examples ./examples

FROM python:3.12-slim AS final

RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid 10001 --no-create-home app

WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /app/agent_serve ./agent_serve
COPY --from=builder /app/src ./src
COPY --from=builder /app/examples ./examples

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    DEMO_HOST=0.0.0.0 \
    DEMO_PORT=8080

USER 10001:10001
EXPOSE 8080

HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=2)"

CMD ["python", "examples/demo_app.py"]
