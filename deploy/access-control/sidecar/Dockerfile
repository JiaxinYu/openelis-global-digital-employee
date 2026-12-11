# access-gateway sidecar.  Default base python:3.12-slim (amd64 + arm64, pip install at build time).
# Offline hosts: --build-arg BASE_IMAGE=<any image that already has python3.12 + httpx + psycopg>; pip is then skipped.
ARG BASE_IMAGE=python:3.12-slim
FROM ${BASE_IMAGE}
# DE api base images end with a non-root USER (uid 999); pip install needs root. Final USER is set below.
USER root
WORKDIR /srv/acl
COPY requirements.txt .
RUN python -c "import httpx, psycopg, cryptography, segno" 2>/dev/null || pip install --no-cache-dir -r requirements.txt
COPY app.py audit.py audit_db.py guard_client.py ./
COPY login_audit.py ./
COPY mfa.py ./
COPY policy ./policy
COPY tools ./tools
USER 10001:10001
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
ENTRYPOINT ["python", "-u", "/srv/acl/app.py"]
