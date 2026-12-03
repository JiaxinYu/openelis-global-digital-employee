# OpenELIS Global — Digital Employee (數位員工系統)

Built on top of **OpenELIS Global 2** (`Java 21 / Spring Boot` + `React IBM Carbon` + `PostgreSQL`), this module adds a persistent bottom-right **Digital Employee Widget** backed by an isolated **Python FastAPI** microservice and a thin **Spring Boot Auth/RBAC Bridge**.

## Documentation & Specifications

- [Development Specification (開發規格書)](./development_spec.md)
- [Test & QA Specification (測試規格書)](./test_spec.md)
- [Independent QA Verification Report — `APPROVED` (獨立 QA 驗收報告)](./qa_verification_report.md)

## Repository Layout (Digital Employee Additions)

| Path | Description |
| :--- | :--- |
| `services/digital-employee/` | Independent Python FastAPI agent service (LLM adapters, semantic analytics + AST SQL Guard, CSV/PDF export, APScheduler, Webhook HMAC + SSRF guard, HITL confirmation manager, Append-Only Audit Log, DB migration) |
| `src/main/java/org/openelisglobal/digitalemployee/` | Thin OpenELIS Spring Boot Auth/RBAC Bridge (`/rest/digital-employee/**` with HMAC-SHA256 context signing & SSE streaming) |
| `frontend/src/components/digitalEmployee/` | Bottom-right IBM Carbon Widget (`en` default / `zh-TW` toggle, inline SVG charts, HITL cards, Option B `FormActionBridge` with Undo & strict No Auto-Submit) |
| `frontend/src/App.jsx` | Minimal core integration mounting `<DigitalEmployeeProvider>` and `<DigitalEmployeeWidget />` |
| `docker-compose.digital-employee.yml` | Docker Compose overlay (compatible with OpenELIS Light Mode, includes auto-migration init service & optional `ollama` profile) |
| `.env.digital-employee.example` | Environment variable template for dev/cloud/local-only deployments |
| `tests/digital-employee/` | Independent L1–L5 QA verification suite (pytest, Java Bridge harness, Vitest, Playwright Chromium E2E) |
| `docs/digital-employee/` | Development specification, test specification, and QA verification report |

## Quick Start

### 1. Docker Compose (Recommended)

```bash
cp .env.digital-employee.example .env.digital-employee
# Edit BRIDGE_SHARED_SECRET / WEBHOOK_SECRET_ENCRYPTION_KEY as needed

# Development / Mock mode (with OpenELIS)
docker compose -f docker-compose.yml -f docker-compose.digital-employee.yml \
  --env-file .env.digital-employee up -d

# Air-gapped / Local-only LLM deployment (Ollama)
# Set DEPLOYMENT_PRIVACY_MODE=local_only, LLM_PROVIDER=openai_compatible,
# LLM_BASE_URL=http://ollama:11434/v1 in .env.digital-employee
docker compose -f docker-compose.yml -f docker-compose.digital-employee.yml \
  --profile ollama --env-file .env.digital-employee up -d
```

### 2. Local Python Service Development

```bash
cd services/digital-employee
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m app.db.migrate
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

### 3. Frontend Build & Lint

```bash
cd frontend
npm install
npx eslint --max-warnings=0 src/components/digitalEmployee/
npm run build
```

## Running the Independent QA Suite

- **Python Backend (L1–L3, L5)** (requires PostgreSQL test DB configured via env vars in `tests/digital-employee/conftest.py`):
  ```bash
  cd tests/digital-employee
  python3 -m venv .venv
  .venv/bin/pip install -r ../../services/digital-employee/requirements.txt pytest pytest-asyncio pytest-cov pypdf
  .venv/bin/pytest -v --cov=app
  ```
- **Java Spring Boot Bridge**:
  ```bash
  bash tests/digital-employee/java/run_java_bridge_tests.sh
  ```
- **Frontend Component Tests (Vitest)**:
  ```bash
  cd tests/digital-employee/frontend
  npm install && npx vitest run --coverage
  ```
- **Playwright Chromium E2E**:
  ```bash
  python3 tests/digital-employee/e2e/run_e2e.py
  ```
