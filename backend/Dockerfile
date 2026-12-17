# API (+ optional in-process worker) image for hosted deployment, e.g. Render's free web service.
# Build from the repository root:  docker build -t ap-agent-api backend
#
# Ubuntu 24.04 ships Python 3.12 (this project's pinned version) and Tesseract 5 as distribution packages.
FROM ubuntu:24.04

# tesseract-ocr: the real OCR engine behind the Tesseract adapter. git: uv fetches the pinned integration-core commit.
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      python3.12 python3.12-venv tesseract-ocr tesseract-ocr-eng git ca-certificates \
 && rm -rf /var/lib/apt/lists/*

# uv from PyPI, in its own venv (the system Python is externally managed).
RUN python3.12 -m venv /opt/uv && /opt/uv/bin/pip install --no-cache-dir "uv>=0.11,<0.12"
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PYTHON=python3.12 PYTHONUNBUFFERED=1

WORKDIR /app
# Dependencies first (cached layer), exactly as locked in uv.lock.
COPY pyproject.toml uv.lock ./
RUN /opt/uv/bin/uv sync --frozen --no-dev
COPY alembic.ini ./
COPY alembic ./alembic
COPY ap_agent ./ap_agent

RUN useradd --system --uid 10001 --home-dir /app app && mkdir -p /app/var && chown app /app/var
USER app
ENV PATH="/app/.venv/bin:$PATH" PORT=8000
EXPOSE 8000
# Start-up: optional migrations + one-time demo seed (ap_agent/bootstrap.py; both off unless configured), then the API.
# Hosts such as Render set $PORT. --proxy-headers: the platform terminates TLS in front of the container.
CMD ["sh", "-c", "python -m ap_agent.bootstrap && exec uvicorn ap_agent.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
