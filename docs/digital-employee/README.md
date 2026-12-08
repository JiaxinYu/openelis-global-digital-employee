# OpenELIS Global — Digital Employee (數位員工系統)

Built on top of **OpenELIS Global 2** (`Java 21 / Spring Boot` + `React IBM Carbon` + `PostgreSQL`), this module adds a persistent bottom-right **Digital Employee Widget** backed by an isolated **Python FastAPI** microservice and a thin **Spring Boot Auth/RBAC Bridge**.

## Documentation & Specifications

- [Development Specification (開發規格書)](./development_spec.md)
- [Test & QA Specification (測試規格書)](./test_spec.md)
- [Independent QA Verification Report — `APPROVED` (獨立 QA 驗收報告)](./qa_verification_report.md)
- [Full OpenELIS Trial Site — 完整 OE ＋ 數位員工臨時公開試用站 (`deploy/trial-full`)](../../deploy/trial-full/README.md)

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
# Also set ADMIN_DATABASE_URL (see "Migration admin connection" below); its password
# must equal ADMIN_PASSWORD from the OpenELIS .env

# Development / Mock mode (with OpenELIS)
docker compose -f build.docker-compose.yml -f docker-compose.digital-employee.yml \
  --env-file .env.digital-employee up -d

# Air-gapped / Local-only LLM deployment (Ollama)
# Set DEPLOYMENT_PRIVACY_MODE=local_only, LLM_PROVIDER=openai_compatible,
# LLM_BASE_URL=http://ollama:11434/v1 in .env.digital-employee
docker compose -f build.docker-compose.yml -f docker-compose.digital-employee.yml \
  --profile ollama --env-file .env.digital-employee up -d
```

#### Migration admin connection (`ADMIN_DATABASE_URL`)

The one-shot `digital-employee-migrate` container runs
`services/digital-employee/migrations/001_agent_meta_and_roles.sql`, which must
`CREATE ROLE` (`oe_agent_ro`, `oe_agent_app`), create the `agent_meta` schema and
`GRANT` privileges. This requires a superuser (or `CREATEROLE`) connection:

- Use the database superuser `admin`:
  `ADMIN_DATABASE_URL=postgresql://admin:<password>@db.openelis.org:5432/clinlims`.
- **Consistency requirement:** `<password>` must equal `ADMIN_PASSWORD` in the OpenELIS
  `.env` (`build.docker-compose.yml` passes it to the DB container as
  `DB_SUPERUSER_PASSWORD=${ADMIN_PASSWORD:-superuser}`). If `ADMIN_DATABASE_URL` is unset,
  the compose default is `postgresql://admin:${ADMIN_PASSWORD:-superuser}@...`, which is
  consistent automatically.
- URL-encode special characters in the password (`@` → `%40`, `/` → `%2F`, `:` → `%3A`).
- **Why not `clinlims`?** `db/dbInit/permissions.psql` creates `clinlims` as an ordinary
  application account (not superuser, no `CREATEROLE`), so the migration fails with
  `permission denied to create role`.
- This connection is used only by the migrate container. Runtime `DATABASE_URL` /
  `CLINLIMS_RO_DATABASE_URL` use the low-privilege `oe_agent_app` / `oe_agent_ro` accounts.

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
- **Frontend Component Tests (Vitest)** (the Vitest config reuses React/Carbon/plugins from `frontend/node_modules`, so install `frontend/` first):
  ```bash
  (cd frontend && npm ci)
  cd tests/digital-employee/frontend
  npm ci && ./node_modules/.bin/vitest run --config ./vitest.config.mjs --coverage
  ```
- **Playwright Chromium E2E** (browsers are looked up in `$PLAYWRIGHT_BROWSERS_PATH`, default `/opt/ms-playwright`):
  ```bash
  PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright npx playwright install chromium   # once; any writable path works
  python3 tests/digital-employee/e2e/run_e2e.py
  ```
- **Compose configuration check** (the base file is `build.docker-compose.yml`; a root `docker-compose.yml` is git-ignored):
  ```bash
  docker compose -f build.docker-compose.yml -f docker-compose.digital-employee.yml config --quiet
  ```
- **LLM privacy (`local_only`)**: whether `LLM_BASE_URL` is "local" is decided from the URL text only (loopback/private IP literal, `localhost`, `ollama`/`vllm`/`local-llm`, `*.local`, `*.internal`, or a host listed in `LOCAL_LLM_HOSTS`), never from DNS answers; anything else is treated as a cloud endpoint (startup is refused in `local_only`, PHI is redacted in `dev_hybrid`).
