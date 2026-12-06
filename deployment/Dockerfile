# repo-mcp sidecar image (generic: no project code, no credentials).
# Dependencies are installed from uv.lock, so rebuilds are reproducible.
#
# Build from the repository root:
#   docker build -f deployment/Dockerfile -t repo-mcp:local .
# Run (see compose.example.yaml for the hardened setup):
#   docker run --rm --read-only -v /path/to/project:/repo:ro \
#     -v ./repo-mcp.sidecar.yaml:/config/repo-mcp.yaml:ro repo-mcp:local
ARG PYTHON_IMAGE=python:3.13-slim

# Build stage: install exactly the versions pinned in uv.lock into a self-contained venv.
FROM ${PYTHON_IMAGE} AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON=/usr/local/bin/python3 \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1
WORKDIR /src
# Dependencies first (cached layer), then the project itself; --locked fails if uv.lock is stale.
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

# Runtime stage: same base image (the venv links to its interpreter), no uv, no sources.
FROM ${PYTHON_IMAGE}

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH=/opt/venv/bin:$PATH \
    REPO_MCP_CONFIG=/config/repo-mcp.yaml

# git for the git_* tools (optional at runtime: they are disabled if git is missing).
RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

COPY --from=build /opt/venv /opt/venv

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin repo-mcp
USER 10001
WORKDIR /tmp

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"]
ENTRYPOINT ["repo-mcp"]
CMD ["serve"]
