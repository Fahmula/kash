# Multi-stage production Dockerfile for Kash
FROM python:3.13-slim AS builder

WORKDIR /app

# Install build dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# uv installs the exact versions in uv.lock, the ones CI tested. (pip would take whatever
# was newest on PyPI at build time.)
COPY --from=ghcr.io/astral-sh/uv:0.12.1 /uv /bin/uv
# Compile .pyc files now (the app user can't write them); copy files into the venv rather
# than hard-link them from uv's cache; use this image's Python, never download one.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

# Dependencies first, in their own layer, so a code change doesn't reinstall them.
# --frozen: fail rather than build if uv.lock is out of date with pyproject.toml.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

COPY README.md ./
COPY src/ ./src/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable

FROM python:3.13-slim AS runner

# Icon for Unraid (and compose managers that read it): the app's own icon, from this repo.
# Published images keep this URL, so the file must stay at that path.
LABEL org.opencontainers.image.title="Kash" \
      org.opencontainers.image.description="Self-hosted personal finance and budgeting" \
      net.unraid.docker.icon="https://raw.githubusercontent.com/Fahmula/kash/main/src/kash/web/static/icons/icon-512.png" \
      net.unraid.docker.webui="http://[IP]:[PORT:8000]/"

WORKDIR /app

# tzdata: time zones for SYNC_TIMEZONE (the slim image has none)
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    curl \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

# Create non-root user
RUN useradd -m -u 1000 kashuser

# Kash and its dependencies, in a virtual environment that uses this image's Python
COPY --from=builder /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH"

USER kashuser

# Defaults for a container started without compose (e.g. from Unraid's UI).
# Kash stores nothing on disk: all data is in PostgreSQL, so no volume is needed.
ENV ENVIRONMENT=production \
    DEBUG=false \
    SYNC_SCHEDULE_HOURS=0,4,8,12,16,20 \
    SYNC_TIMEZONE=America/New_York \
    TZ=America/New_York \
    PYTHONUNBUFFERED=1

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:8000/healthz || exit 1

# One worker: the automatic bank sync runs inside the app process.
# Behind a reverse proxy, set FORWARDED_ALLOW_IPS to the proxy's address so the
# real client IP (used to limit failed logins) and https scheme are trusted.
CMD ["uvicorn", "kash.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
