FROM python:3.12-slim

# Non-root user for security
RUN groupadd --gid 1001 reteq && \
    useradd --uid 1001 --gid reteq --shell /bin/bash --create-home reteq

WORKDIR /app

# Install system deps (needed for asyncpg and psycopg2)
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq-dev gcc curl \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies (cached layer)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY app/ ./app/

# Create directories for AI model persistence and certs
RUN mkdir -p /app/ai_models && chown -R reteq:reteq /app

USER reteq

EXPOSE 8000

# Health check
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -f http://localhost:8000/api/v1/health/ping || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--workers", "1", "--log-level", "info", "--no-access-log"]
