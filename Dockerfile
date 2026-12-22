# syntax=docker/dockerfile:1
# Python 3.13 matches the newest version the CI tests.
FROM python:3.13-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --extra mcp --no-install-project
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --extra mcp --no-editable

FROM python:3.13-slim
LABEL org.opencontainers.image.source="https://github.com/sinanerdinc/btcturk-global" \
      org.opencontainers.image.description="BtcTurk Global MCP server (stdio)" \
      org.opencontainers.image.licenses="MIT"
ENV PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"
RUN useradd --create-home --uid 10001 app
COPY --from=builder --chown=app:app /app/.venv /app/.venv
USER app
WORKDIR /home/app
# stdio transport: run with `docker run -i` (no -t, a TTY corrupts the protocol stream).
ENTRYPOINT ["btcturk-global-mcp"]
