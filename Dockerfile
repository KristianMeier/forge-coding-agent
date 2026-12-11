# The learning site: React frontend + FastAPI server. Start it with `docker compose up`.

# 1. Build the frontend. Only dist/ is used further down.
FROM node:24-alpine AS frontend
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-fund --no-audit
COPY frontend/ ./
RUN npm run build

# 2. Install Python dependencies from the lock file.
FROM python:3.12-slim AS python
COPY --from=ghcr.io/astral-sh/uv:0.9.9 /uv /bin/uv
WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --extra web --no-install-project
COPY forge/ forge/
RUN uv sync --frozen --no-dev --extra web --no-editable

# 3. The image that runs: no Node, no uv, no root.
FROM python:3.12-slim
# git is used by the "Spørg først" walkthrough.
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
RUN useradd --create-home --uid 10001 forge && install -d -o forge /demo
COPY --from=python /app/.venv /app/.venv
COPY --from=frontend /src/dist /app/dist
ENV PATH=/app/.venv/bin:$PATH FORGE_WEB_DIST=/app/dist FORGE_DEMO_DIR=/demo PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER forge
EXPOSE 8080
CMD ["uvicorn", "--factory", "forge.web.app:from_env", "--host", "0.0.0.0", "--port", "8080"]
