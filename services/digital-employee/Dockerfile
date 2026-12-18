FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Create non-root user for security hardening
RUN groupadd -r oeagent && useradd -r -g oeagent oeagent

# Apply Debian security updates (fixed libc6/openssl/libzstd CVEs lag behind the published base tag)
# and refresh the build tooling bundled with the base image (setuptools 70.x: CVE-2025-47273).
RUN apt-get update && apt-get -y --no-install-recommends upgrade \
    && apt-get install -y --no-install-recommends fonts-wqy-zenhei \
    && rm -rf /var/lib/apt/lists/*

# requirements.lock.txt is generated from requirements.txt (see docs/security/DEPENDENCY_SCAN_1211.md):
#   uv pip compile requirements.txt --generate-hashes --universal --python-version 3.12 -o requirements.lock.txt
COPY requirements.txt requirements.lock.txt /app/
RUN pip install --upgrade pip "setuptools>=78.1.1" && pip install --require-hashes -r /app/requirements.lock.txt

COPY app /app/app
COPY migrations /app/migrations
COPY entrypoint.sh /app/entrypoint.sh

RUN chmod +x /app/entrypoint.sh && mkdir -p /var/lib/oe-de-exports && chown -R oeagent:oeagent /app /var/lib/oe-de-exports

USER oeagent

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"

ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
