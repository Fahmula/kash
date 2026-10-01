# Multi-stage production Dockerfile for Kash
FROM python:3.13-slim AS builder

WORKDIR /app

# Install build dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY src/ ./src/

RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir .

FROM python:3.13-slim AS runner

# Icon for Unraid (and compose managers that read it); the image lives in the public
# Fahmula/kash-assets repo because this one is private.
LABEL org.opencontainers.image.title="Kash" \
      org.opencontainers.image.description="Self-hosted personal finance and budgeting" \
      net.unraid.docker.icon="https://raw.githubusercontent.com/Fahmula/kash-assets/refs/heads/main/kash.png" \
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

COPY --from=builder /usr/local/lib/python3.13/site-packages /usr/local/lib/python3.13/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin
COPY --from=builder /app /app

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
