# L6 Engineering: Deployment Configuration

# Base image with Python 3.11
FROM python:3.11-slim as builder

# Set working directory
WORKDIR /app

# Install build dependencies
RUN pip install --upgrade pip && \
    pip install poetry poetry-plugin-export

# Copy dependency files
COPY pyproject.toml poetry.lock* README.md ./

# Install dependencies (isolated)
RUN poetry export -f requirements.txt --output requirements.txt --without-hashes && \
    pip install --user -r requirements.txt

# --- Runtime Stage ---
FROM python:3.11-slim

# Set working directory
WORKDIR /app

# Create non-root user
RUN useradd -m -u 1000 entelechy && \
    mkdir -p /app/data /app/logs && \
    chown -R entelechy:entelechy /app

# Copy dependencies from builder
COPY --from=builder /root/.local /home/entelechy/.local
COPY --from=builder /app/requirements.txt /app/

# Copy application code
COPY --chown=entelechy:entelechy . .

# Switch to non-root user
USER entelechy

# Add local bin to path
ENV PATH=/home/entelechy/.local/bin:$PATH
ENV PYTHONPATH=/app

# Set environment variables
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    ENTELECHY_ENV=production

# Expose ports (API server)
EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health', timeout=3)" || exit 1

# The API refuses this external bind unless a pairing token already exists or
# ENTELECHY_DEVICE_TOKEN_FILE points at a mounted secret.
CMD ["python", "-m", "entelechy.main", "serve", "--host", "0.0.0.0", "--port", "8000"]
