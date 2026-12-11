# Alpha Harness as a hosted app: see RAILWAY.md.

FROM node:26-slim AS ui
RUN npm install --global pnpm@12.6.0
WORKDIR /src/frontend
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml ./
COPY frontend/tools/codegen/package.json tools/codegen/
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
RUN pnpm build

FROM python:3.14-slim AS app
COPY --from=ghcr.io/astral-sh/uv:0.12.18 /uv /bin/uv
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never
WORKDIR /src/backend
COPY backend/pyproject.toml backend/uv.lock backend/.python-version ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/src ./src
COPY --from=ui /src/backend/src/alpha_harness/web ./src/alpha_harness/web
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.14-slim
COPY --from=app /src/backend/.venv /src/backend/.venv
ENV ALPHA_HARNESS_DATA_DIR=/data/alpha-harness PYTHONUNBUFFERED=1
CMD ["/src/backend/.venv/bin/python", "-m", "alpha_harness.hosted"]
