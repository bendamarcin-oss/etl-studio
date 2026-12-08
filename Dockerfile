# Etap 1: build edytora (trafia do src/etl_studio/static)
FROM node:22-slim AS web
WORKDIR /app/web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# Etap 2: aplikacja w Pythonie
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
COPY --from=web /app/src/etl_studio/static ./src/etl_studio/static
COPY examples ./examples
RUN uv sync --frozen --no-dev
# Chromium do stron renderowanych JavaScriptem (komponent „Strona WWW”, opcja „Renderuj JavaScript”)
# (sterownik Playwright potrzebuje libatomic1, którego nie ma w obrazie slim)
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && /app/.venv/bin/playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*

ENV ETL_HOST=0.0.0.0 \
    ETL_PORT=8765 \
    ETL_FLOWS_DIR=/data \
    PATH="/app/.venv/bin:$PATH"
VOLUME /data
EXPOSE 8765
CMD ["etl-studio-server"]
