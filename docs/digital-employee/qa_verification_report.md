# OpenELIS Global Digital Employee — Independent QA Verification Report (Round 3 — Re-verification 2026-12-07)

- **Report Date**: `2026-12-07`
- **Verification Round**: **Round 3 (full re-verification on a clean checkout, HEAD `c5c8c5c`, after the 2026-12-07 fixes)**. The **Round 2 (2026-12-03)** content is kept below as **history**; every Round 2 figure is labelled `Historical (Round 2, 2026-12-03)` and is not the current conclusion.
- **QA Agent**: Independent QA / Test Agent (this Round 3 report update changed documentation only; no program or test code was modified)
- **Specifications Audited**:
  - [test_spec.md](./test_spec.md) (`v1.0-draft`, 63 Core Test Cases across L1–L5)
  - [development_spec.md](./development_spec.md) (`v1.0-draft`)
- **Independent QA Test Suite Location**: `tests/digital-employee/` (repo-relative)
- **Current Result (Round 3)**: **63 / 63 test cases passed, 0 failed, 0 skipped** (synthetic data, mock LLM), valid only under the scope and environment limits below.
- **Historical Verdict (Round 2, 2026-12-03)**: `APPROVED`

> [!NOTE]
> **Current conclusion (Round 3, 2026-12-07): 63 / 63 passed (0 failed, 0 skipped).**
> - **How 63 is composed**: 62 cases are covered by the local test suites (pytest 129 passed, Vitest 17 passed, Java Bridge 7/7, Playwright E2E 20/20). `TC-NFR-003` is covered by the container run in §3.5. The case-to-suite mapping is a mechanical match on test names, not a manual audit of every assertion.
> - **Local-suite environment**: PostgreSQL 17.12 (Debian 13), database and box time zone `Asia/Taipei`, Python 3.11.18, pytest 9.2.0, OpenJDK 21, Node v24, Playwright 1.58.2 with `chromium-headless-shell` 1208 (Chrome Headless Shell 145). DNS was not bypassed.
> - **Container environment (`TC-NFR-003`)**: Docker 26.1.5, docker-compose 2.26.1; the database container is built from `db/Dockerfile` (postgres:14.24). Only `db.openelis.org`, `digital-employee-migrate` and `digital-employee-api` were started. **The full OpenELIS stack (`oe.openelis.org`, `fhir`, `frontend`, `proxy`, `certs`) was not started**, so full-stack one-click startup is not covered.
> - **Limits**: local suites ran on PostgreSQL 17.12 while the container run used PostgreSQL 14.24; synthetic data and the mock LLM only.

> [!NOTE]
> **Fixes behind the Round 3 result (2026-12-07):**
> - **Case count**: earlier text said "57"; counting the unique `TC-` IDs in `test_spec.md` §3 (and the RTM in §4) gives **63**: UI 8, AUTH 7, SCH 8, WH 8, ANL 8, FORM 8, LLM 6, AUD 6, NFR 4.
> - **Compose check command**: a root `docker-compose.yml` is git-ignored (developer specific), so the check uses the repo-tracked base `build.docker-compose.yml` (see §3.5).
> - **`TC-NFR-003` pre-fix failure (resolved)**: the example env file set `ADMIN_DATABASE_URL` with the `clinlims` account, and the migration failed with `permission denied to create role` (migrate exited 1, api never started). It now uses the `admin` account.
> - **Environment independence (resolved)**: `TC-LLM-003/004` and `TC-SCH-006` previously failed on this box (DNS-based local/cloud decision and a time-zone string comparison). Local-vs-cloud is now decided from the URL text (`LOCAL_LLM_HOSTS`) and `TC-SCH-006` compares instants; all three pass today.
> - Frontend QA dependencies are declared in `tests/digital-employee/frontend/package.json` (run `npm ci` in `frontend/` first, then `npm ci` in `tests/digital-employee/frontend/`).

> [!NOTE]
> **Historical (Round 2, 2026-12-03), superseded:** 63 / 63 signed off as `APPROVED` with pytest `102 passed`, PostgreSQL 16, `chromium-1255`, backend coverage 87 % (2573 stmts) and Vitest Lines 82.38 %. The PostgreSQL 16 named in that text matches neither tested version (17.12 local, 14.24 container) and is kept only as a record.

---

## 1. Executive Execution Summary (Round 3 — Current, 2026-12-07)

| Verification Layer | Framework & Real Infrastructure | Executed | Passed | Failed | Coverage | Gate Status |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **L1 + L2 + L3 + L5 Python Backend** | `pytest 9.2.0` + `pytest-cov` on Python 3.11.18 against local PostgreSQL 17.12 (Debian 13, time zone `Asia/Taipei`), real `MockWebhookReceiver`, `InternalCanaryServer`, `MockOpenAICompatibleServer` | **129** | **129** | **0** (0 skipped) | **87%** line (2583 stmts, 324 miss; gate `>= 85%`) | **PASS** |
| **L1 + L2 Java Spring Boot Bridge** | Standalone `javac` + `java` (OpenJDK 21) verifier compiling production `DigitalEmployeeProperties`, `DigitalEmployeeContextSigner`, `DigitalEmployeeBridgeController` + embedded `HttpServer` + cross-language Python HMAC verifier | **7** + cross-lang | **7** + pass | **0** | All 3 production classes exercised | **PASS** |
| **L1 Frontend Component & Bridge** | Isolated `Vitest 4.1.11` + RTL + `@vitest/coverage-v8` on Node v24, on `frontend/src/components/digitalEmployee/` | **17** | **17** | **0** | **82.38%** Lines (Statements 79.27%, Branches 61.75%, Functions 81.81%; gate `>= 80%` on Lines) | **PASS** |
| **L4 + L5 Real Browser Playwright E2E** | Playwright 1.58.2 + `chromium-headless-shell` 1208 (Chrome Headless Shell 145) against live `uvicorn` FastAPI (:18090) + local PostgreSQL 17.12 + `MockWebhookReceiver` + Vite React Harness (:15173) with HMAC-SHA256 Bridge Proxy + live FastAPI stop/restart | **20** | **20** | **0** | Full UI + Network + L5 offline audit | **PASS** |
| **Static check (ESLint)** | ESLint on the frontend sources | — | — | **0 errors, 0 warnings** | — | **PASS** |
| **L5 Compose config + `entrypoint.sh` auto-migration** | `docker compose -f build.docker-compose.yml -f docker-compose.digital-employee.yml config --quiet` (exit 0) + `entrypoint.sh` auto-migration (`mig=0`) | **2** | **2** | **0** | 9 `agent_meta` tables created | **PASS** |
| **L5 Container start-up (`TC-NFR-003`)** | Docker 26.1.5 / docker-compose 2.26.1; only `db.openelis.org` (postgres:14.24 from `db/Dockerfile`), `digital-employee-migrate`, `digital-employee-api`; clean volume. **Full OpenELIS not started.** | **1** | **1** | **0** | api healthy at ~30 s, migrate `Exited (0)`, `/health` 200, 9 `agent_meta` tables | **PASS** (scope-limited) |

### Core 63-Case RTM Summary (Round 3 — Current)
- **Total Core Test Cases (`test_spec.md` Section 3)**: **63**
- **Passed**: **63 / 63 (`100.0%`)** — 62 via the local suites, `TC-NFR-003` via the container run (db + migrate + api only). The case mapping is a mechanical match on test names.
- **Failed**: **0**
- **Skipped**: **0**
- **Scope limits**: synthetic data and mock LLM only; full OpenELIS stack not started; local suites on PostgreSQL 17.12, container run on PostgreSQL 14.24.

### Historical (Round 2, 2026-12-03) — superseded, kept for the record

| Verification Layer | Framework & Real Infrastructure (Round 2) | Executed | Passed | Failed | Coverage | Gate Status |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **L1 + L2 + L3 + L5 Python Backend** | `pytest` + `pytest-cov` against fresh PostgreSQL 16 (`oe-qa-postgres`, `clinlims` + `agent_meta` + `oe_agent_ro` + `oe_agent_app`), real `MockWebhookReceiver`, `InternalCanaryServer`, `MockOpenAICompatibleServer` | **102** | **102** | **0** | **87%** line (2573 stmts, 332 miss) | PASS (at the time) |
| **L1 + L2 Java Spring Boot Bridge** | Standalone `javac` + `java` verifier + cross-language Python HMAC verifier | **7** + cross-lang | **7** + pass | **0** | All 3 production classes exercised | PASS (at the time) |
| **L1 Frontend Component & Bridge** | `Vitest 4.1.11` + RTL + `@vitest/coverage-v8` | **17** | **17** | **0** | **82.38%** line | PASS (at the time) |
| **L4 + L5 Real Browser Playwright E2E** | Real headless Chromium (`chromium-1255`) against live `uvicorn` (:18090) + PostgreSQL 16 (:55432) + `MockWebhookReceiver` (:18091) + Vite harness (:15173) | **20** | **20** | **0** | Full UI + Network + L5 offline audit | PASS (at the time) |
| **L5 Container / Compose & Auto-Migration** | `docker compose ... config` + `entrypoint.sh` `AUTO_RUN_MIGRATIONS=true` against a freshly dropped `agent_meta` schema on PostgreSQL 16 | **3** | **3** | **0** | 9/9 `agent_meta` tables auto-created | PASS (at the time) |

Round 2 recorded 63 / 63 (case count corrected from 57), 0 failed, 0 skipped, and zero open defects (`P0`–`P3` = 0).

---

## 2. Round 1 Defect Remediation Verification Table (Historical — Round 2 evidence)

All 10 findings from Round 1 were independently re-tested in Round 2 and verified **CLOSED**. The evidence column is Round 2 (2026-12-03) evidence, except where a 2026-12-07 note is stated explicitly.

| Defect ID | Severity | Mapped TC(s) | Summary of Issue | Round 2 Verification Evidence (historical) | Status |
| :--- | :---: | :--- | :--- | :--- | :---: |
| **`DEF-001`** | Critical (P1) | `TC-ANL-008` | Unhandled `QueryCanceled` (raw 500) on `statement_timeout` | Slow guarded SQL cancelled within 1s and returned structured HTTP `408` (`QUERY_TIMEOUT`) with bilingual message | **CLOSED** |
| **`DEF-002`** | High (P2) | `TC-FORM-004` | Controlled React checkbox state not updated on Apply; greedy `key=value` regex | Both Vitest React controlled form test (`st.urgent === true`) and Playwright Chromium E2E (`#urgentFlag` checked + React state `urgentFlag: true` + Undo restored `false`) passed | **CLOSED** |
| **`DEF-003`** | High (P2) | `TC-AUTH-005`, `TC-LLM-001`, `TC-FORM-008` | Built-in Quick Prompts `"Show weekly lab volume"` & `"Show my daily to-do summary"` misrouted to `propose_schedule` | `"Show weekly lab volume"` routed to `REPORT_LAB_VOLUME` analytics (50/50); `"Show my daily to-do summary"` returned `REPORT_PENDING_VALIDATION` + Deep Links & SPA-navigated to `/ResultValidation` in Playwright | **CLOSED** |
| **`DEF-004`** | High (P2) | `TC-SCH-006` | Manual `Run Now` overwrote `schedules.next_run_at` | `Run Now` created `MANUAL` run while keeping `2030-01-07T08:00:00+00:00` untouched | **CLOSED** |
| **`DEF-005`** | High (P2) | `TC-WH-007` | Webhook retry executed 4 attempts instead of 3 before `DEAD_LETTER` | Persistent HTTP 500 recorded `status == "DEAD_LETTER"`, `attempt_count == 3`, `http_status == 500` | **CLOSED** |
| **`DEF-006`** | High (P2) | `TC-SCH-003` | Invalid / `<5m` Cron returned HTTP `422` instead of `400` | All 6 invalid/high-frequency cron inputs returned HTTP `400` with `code == "VALIDATION_ERROR"` | **CLOSED** |
| **`DEF-007`** | High (P2) | `TC-AUD-001` | Expired Pending Action returned HTTP `409` instead of `410`/`400` | Expired action returned HTTP `410` with `code == "ACTION_EXPIRED"` and did not execute | **CLOSED** |
| **`DEF-008`** | High (P2) | `TC-NFR-003` | Compose/Dockerfile did not auto-run `agent_meta` migration | Round 2: `docker-compose.digital-employee.yml` (`digital-employee-migrate` init service + `service_completed_successfully`) validated (`MERGED_COMPOSE_VALID`); `entrypoint.sh` with `AUTO_RUN_MIGRATIONS=true` recreated all 9 `agent_meta` tables from a dropped schema. **2026-12-07 (Round 3)**: containerized run (db + migrate + api only, container PostgreSQL 14.24) reached healthy in ~30 s, migrate Exited (0), `/health` 200, 9 tables; `ADMIN_DATABASE_URL` example fixed to the `admin` account (previously `permission denied to create role`) | **CLOSED** |
| **`DEF-009`** | Medium (P3) | Coverage Gate | Backend coverage `82%` `< 85%` | Expanded QA integration tests covering `migrate.py`, SSE chat, `/conversations`, `/metrics`, `SCHEDULE_UPDATE`, `WEBHOOK_UPDATE/DELETE`, notifications mark-read -> **`87%`** line coverage (`>= 85%`) | **CLOSED** |
| **`DEF-010`** | Low (P3) | UI Console | Carbon `IconButton` PropType warning on `kind="danger--ghost"` | Vitest run produced **0** Carbon `Button`/`IconButton` PropType warnings | **CLOSED** |

---

## 3. Exact Commands Executed & Coverage Metrics (Round 3 — 2026-12-07)

All commands run from the repository root unless a `cd` is shown; paths are repo-relative. Outputs below are taken from the 2026-12-07 run logs.

### 3.1 Python Backend L1/L2/L3/L5 (`pytest` + `pytest-cov`, local PostgreSQL 17.12)
```bash
cd tests/digital-employee
./.venv/bin/pytest -v --tb=short --cov=app --cov-report=term-missing
```
- **Environment**: Python 3.11.18, pytest 9.2.0 (pytest-cov 7.1.0, anyio 4.16.0, pytest-asyncio 1.5.0), PostgreSQL 17.12 (Debian 13), time zone `Asia/Taipei`; 129 items collected from `unit` and `integration`.
- **Output**: `129 passed, 3 warnings in 9.38s` (0 failed, 0 skipped)
- **Line Coverage Breakdown (`TOTAL: 87%`, 2583 stmts, 324 miss — PASSES `>= 85%` gate)**:
  - `app/api/orchestrator.py`: **99%** | `app/api/routes.py`: **95%** | `app/api/schemas.py`: **100%**
  - `app/analytics/exporter.py`: **94%** | `app/analytics/templates.py`: **90%** | `app/analytics/sql_guard.py`: **86%**
  - `app/audit/service.py`: **95%** | `app/core/logging.py`: **98%** | `app/core/config.py`: **92%**
  - `app/core/auth.py`: **85%** | `app/core/errors.py`: **86%** | `app/core/privacy.py`: **90%**
  - `app/db/models.py`: **100%** | `app/db/session.py`: **87%** | `app/db/migrate.py`: **72%**
  - `app/hitl/manager.py`: **87%** | `app/notifications/service.py`: **92%** | `app/main.py`: **88%**
  - `app/webhook/crypto.py`: **92%** | `app/webhook/dispatcher.py`: **87%** | `app/webhook/ssrf.py`: **83%**
  - `app/llm/base.py`: **97%** | `app/llm/openai_compatible.py`: **95%** | `app/llm/factory.py`: **94%** | `app/llm/mock_provider.py`: **81%**
  - `app/llm/anthropic_provider.py`: **47%** | `app/llm/gemini_provider.py`: **42%** (cloud providers; not exercised against real endpoints)
  - `app/scheduler/service.py`: **76%**
  - Empty `__init__.py` files: 100% (0 stmts).

### 3.2 Java Spring Boot Bridge Verifier + Cross-Language HMAC Check
```bash
tests/digital-employee/java/run_java_bridge_tests.sh
```
- **Environment**: OpenJDK 21
- **Output**: `[QA-JAVA] SUMMARY: passed=7, failed=0` (exit 0)
- **Cross-language HMAC verification**: passed (the Java-signed header was verified by the Python verifier, as in Round 2).
- **Cross-language HMAC verification (2026-12-07)**: the Python `verify_bridge_headers` verified the signature emitted by the Java side and printed `CROSS-LANG PASS` (user `1001` / `qa_admin` / `Global Administrator` / locale `zh-TW`); a tampered signature was rejected (`AgentError`). This used a temporary QA script that is **not in the repo**. Evidence: `/workspace/research/openelis-de-fix2-logs/11_java_crosslang_hmac.log`.

### 3.3 Frontend L1 Component & Bridge Suite (`Vitest` + `V8 Coverage`) and ESLint
```bash
cd tests/digital-employee/frontend
./node_modules/.bin/vitest run --config ./vitest.config.mjs --coverage
```
- **Environment**: Node v24, Vitest v4.1.11, coverage provider v8
- **Output**: `Test Files 1 passed (1)`, `Tests 17 passed (17)` (exit 0). The log also prints a jsdom `Not implemented: navigation (except hash changes)` message from a link-click test; it does not fail any test.
- **Coverage summary**: Statements **79.27%** (945/1192), Branches **61.75%** (838/1357), Functions **81.81%** (189/231), Lines **82.38%** (912/1107) — PASSES the `>= 80%` gate, which applies to Lines.
- **Per-file breakdown (% Stmts / % Branch / % Funcs / % Lines)**:
  - `api/digitalEmployeeClient.js`: 86.92 / 76.71 / 91.42 / **89.58**
  - `bridge/FormActionBridge.js`: 78.96 / 63.83 / 96 / **82.93**
  - `components/ChartRenderer.jsx`: 94.28 / 60.36 / 100 / **97.97**
  - `components/DigitalEmployeeContext.jsx`: 74 / 37.55 / 81.53 / **77.98**
  - `components/DigitalEmployeeWidget.jsx`: 68.03 / 59.31 / 62.5 / **68.78**
  - `components/HitlActionCard.jsx`: 73.33 / 77.98 / 80 / **78.57**
  - `components/SafeMarkdown.jsx`: 96.15 / 90.9 / 100 / **97.36**
  - `i18n/messages.js`: 95.23 / 70 / 100 / **95.23**
  - (`components/` directory subtotal: 77.37 / 57.99 / 77.1 / 80.28)
- **ESLint**: exit 0, **0 errors, 0 warnings**.

### 3.4 Real Browser Playwright Chromium E2E + L5 Offline Isolation
```bash
tests/digital-employee/.venv/bin/python tests/digital-employee/e2e/run_e2e.py
```
- **Environment**: Playwright 1.58.2, `chromium-headless-shell` 1208 (Chrome Headless Shell 145), local PostgreSQL 17.12
- **Output**: `[QA-E2E] SUMMARY: passed=20, failed=0, total=20` (exit code 0)

### 3.5 Docker Compose Validation, `entrypoint.sh` Auto-Migration and Container Start-up (`TC-NFR-003`)

**Compose configuration check** (exit 0; the 2026-12-07 log shows it was run with the standalone `docker-compose` 2.26.1 binary, which accepts the same arguments):
```bash
docker compose -f build.docker-compose.yml -f docker-compose.digital-employee.yml config --quiet
```

**`entrypoint.sh` auto-migration** (exit 0, `mig=0`):
```
[digital-employee] Running idempotent agent_meta migration...
INFO Applying migration 001_agent_meta_and_roles.sql
INFO Applied 1 migration(s) successfully.
-> agent_meta tables = 9
```

**Container start-up** (Docker 26.1.5, docker-compose 2.26.1; env files derived from the corrected `.env.digital-employee.example`, placeholder passwords only):
```bash
docker compose -f build.docker-compose.yml -f docker-compose.digital-employee.yml \
  --env-file <.env> --env-file <.env.digital-employee> up -d digital-employee-api
```
- **Services started**: `db.openelis.org` (container `openelisglobal-database`, built from `db/Dockerfile`, postgres:14.24), `digital-employee-migrate`, `digital-employee-api` only. **Not started**: `oe.openelis.org`, `fhir`, `frontend`, `proxy`, `certs`.
- **Result (clean volume)**: `up` exit 0; `digital-employee-api` reported `healthy` at 30.3 s (`starting` until then); `digital-employee-migrate` `Exited (0)` (`Applied 1 migration(s) successfully.`); database `Up (healthy)`.
- **`GET /health`**: `HTTP/1.1 200 OK`, body `{"status":"ok","service":"openelis-digital-employee","version":"1.0.0","llm_provider":"mock","privacy_mode":"dev_hybrid","database_ok":true}`.
- **`agent_meta` tables**: `9`.
- **Privacy check**: in the `digital-employee-api` container log and the `compose up` output, the values of `BRIDGE_SHARED_SECRET`, `OE_AGENT_RO_PASSWORD` and `OE_AGENT_APP_PASSWORD` appear 0 times; the value of `ADMIN_PASSWORD` appears 0 times in the api log, the `up` output and the migrate log. Evidence: `/workspace/research/openelis-de-nfr003-logs/56_secret_leak_check_fixed.log`.
- **Fallback with empty `ADMIN_DATABASE_URL`** (compose default `admin:${ADMIN_PASSWORD:-superuser}`): healthy at 30.3 s, `/health` HTTP 200.
- **Pre-fix (historical, resolved)**: with `ADMIN_DATABASE_URL` using the `clinlims` account the migration failed with `permission denied to create role`.
- **Scope limit**: full OpenELIS one-click start-up is not covered by this run.

---

## 4. Full 63-Case Requirements Traceability Matrix (RTM)

**Result column = Round 3 (2026-12-07): all 63 cases PASS.** 62 are covered by the local suites (the case mapping is a mechanical match on test names), and `TC-NFR-003` by the container run in §3.5. **The "Verification Evidence (Round 2, historical)" column is Round 2 (2026-12-03) evidence** and may mention PostgreSQL 16 (`Real PG 16`), which was not the 2026-12-07 environment (local PostgreSQL 17.12, container PostgreSQL 14.24). The `TC-NFR-003` row additionally states the 2026-12-07 container evidence.

| Case ID | Module | Test Name | Level | Result (Round 3) | Verification Evidence (Round 2, historical) |
| :--- | :---: | :--- | :---: | :---: | :--- |
| `TC-UI-001` | A | Bottom-right launcher rendered & non-obscuring | L4 | **PASS** | Playwright Chromium verified FAB coords, Submit & Carbon Modal clickable |
| `TC-UI-002` | A | Default English UI, zero raw i18n keys | L1/L4 | **PASS** | Vitest + Playwright verified `en` default & 100% key parity |
| `TC-UI-003` | A | Toggle `zh-TW`, persist across reload, `zh-TW` reply | L4 | **PASS** | Playwright verified live toggle, `localStorage` persistence & `zh-TW` analytics reply |
| `TC-UI-004` | A | Expand (`420px`), Wide (`760px`), Collapse toggle | L1/L4 | **PASS** | Playwright verified exact bounding box `420px <-> 760px` & collapse |
| `TC-UI-005` | A | SPA route switch preserves chat & updates `page_context` | L4 | **PASS** | Playwright `/SamplePatientEntry -> /ResultValidation` kept history & updated route |
| `TC-UI-006` | A | Unread notification badge sync (`2 -> 1`) | L1/L4 | **PASS** | Vitest + Playwright verified badge decrement on Mark Read |
| `TC-UI-007` | A | XSS chat rendering protection (`window.__xss === undefined`) | L1/L3/L4 | **PASS** | Vitest + Playwright confirmed `<script>`, `<img onerror>`, `javascript:` neutralized |
| `TC-UI-008` | A | Legacy JSP page degradation banner & guidance | L1/L4 | **PASS** | pytest + Vitest + Playwright `/LegacyEntry.do` showed banner, 0 JS errors |
| `TC-AUTH-001` | B | Unauthenticated access rejected `401` (not forwarded) | L2/L3 | **PASS** | Java Bridge Verifier confirmed 401 on empty/expired/anonymous/inactive, 0 upstream hits |
| `TC-AUTH-002` | B | Forged/empty internal Bridge signature rejected `401` | L2/L3 | **PASS** | pytest confirmed `401 INVALID_BRIDGE_SIGNATURE` |
| `TC-AUTH-003` | B | Expired timestamp (`±60s`) replay attack rejected `401` | L2/L3 | **PASS** | pytest confirmed `401 INVALID_BRIDGE_SIGNATURE` |
| `TC-AUTH-004` | B | Lab Tech (`Results`) RBAC boundary + `DENIED` audit log | L2/L3 | **PASS** | pytest confirmed `403 RBAC_FORBIDDEN` on NCE & `SELF`-scoped audit |
| `TC-AUTH-005` | B | Read-only (`Reports`) role limits | L2/L3 | **PASS** | pytest confirmed `"Show weekly lab volume"` analytics + CSV allowed; webhook & Result form fill blocked `403` |
| `TC-AUTH-006` | B | Global Admin full access still constrained by HITL | L2 | **PASS** | pytest confirmed 6 templates, `GLOBAL` audit scope, HITL required |
| `TC-AUTH-007` | B | Revoked account schedule auto-paused `PAUSED_AUTH_REVOKED` | L2/L3 | **PASS** | pytest deactivated real `clinlims.system_user`; verified `SKIPPED_AUTH` + `PAUSED_AUTH_REVOKED` + audit `DENIED` |
| `TC-SCH-001` | C | Schedule create requires HITL (`schedules == 0` before confirm) | L2/L4 | **PASS** | pytest DB count verified `0` schedules / `1 PENDING` action + Playwright UI |
| `TC-SCH-002` | C | Confirm schedule registers APScheduler Job (`ACTIVE`) | L2/L4 | **PASS** | pytest verified `ACTIVE`, `next_run_at`, and APScheduler Job registered |
| `TC-SCH-003` | C | Invalid (`99 * * * *`) & `<5m` (`* * * * *`) Cron rejected `400` | L1/L2 | **PASS** | pytest confirmed HTTP `400 VALIDATION_ERROR` on all 6 invalid/high-frequency crons |
| `TC-SCH-004` | C | 3 Report templates zero-error accuracy vs Seed DB | L2 | **PASS** | Exact match: Volume `50/50`, TAT avg `7.43h` / P90 `20.0h`, Pending Val `6` + CSV downloadable |
| `TC-SCH-005` | C | 3 Monitor templates detect exact anomalies + alerts | L2 | **PASS** | Exact match: Overdue `3`, Abnormal `2`, Open NCE `1`, 3 `WARNING/CRITICAL` alerts |
| `TC-SCH-006` | C | Manual `Run Now` creates `MANUAL` run & preserves `next_run_at` | L2/L4 | **PASS** | pytest confirmed `triggered_by == "MANUAL"` & `next_run_at` preserved (`2030-01-07T08:00:00`) |
| `TC-SCH-007` | C | Schedule Pause, Resume, Soft-Delete (`DELETED`) | L2 | **PASS** | pytest verified APScheduler job removed/re-added/soft-deleted & 404 on run |
| `TC-SCH-008` | C | Schedule DB failure recorded `FAILED` & isolated | L2 | **PASS** | pytest verified `FAILED` + error message, scheduler still running, sibling schedule succeeded |
| `TC-WH-001` | D | SSE real-time notification push (`< 2s`) | L2/L4 | **PASS** | pytest SSE broker (`< 0.1s`) + Playwright live SSE push on Run Now (`577ms`) |
| `TC-WH-002` | D | Webhook HITL & secret shown once (never in `GET /webhooks`) | L2/L3 | **PASS** | pytest verified `secret_once` returned on confirm, completely absent in `GET /webhooks` |
| `TC-WH-003` | D | Webhook HMAC-SHA256 signature verification | L2 | **PASS** | Real `MockWebhookReceiver` recomputed & matched `X-OE-Webhook-Signature` |
| `TC-WH-004` | D | Webhook Payload PHI-Safe audit (0 patient PII leaks) | L2/L3 | **PASS** | Audited raw payload against all synthetic patients' PII: 0 leaks |
| `TC-WH-005` | D | SSRF blocks loopback, RFC1918, metadata, IPv6 (`400`) | L1/L3 | **PASS** | Blocked all targets with `400 WEBHOOK_SSRF_BLOCKED`; `InternalCanaryServer` hit count `0` |
| `TC-WH-006` | D | SSRF blocks `302` redirect to `127.0.0.1` | L2/L3 | **PASS** | Real `MockWebhookReceiver` returned 302 -> marked `BLOCKED_SSRF`, canary hit count `0` |
| `TC-WH-007` | D | Webhook `500` retry -> `DEAD_LETTER` (`attempt_count == 3`) | L2 | **PASS** | pytest confirmed `status == "DEAD_LETTER"`, `attempt_count == 3`, `http_status == 500` |
| `TC-WH-008` | D | Test Webhook (`POST /webhooks/{id}/test`) | L2/L4 | **PASS** | pytest + Playwright UI confirmed `delivered: true`, `http_status: 200`, `event_type: "webhook.test"` |
| `TC-ANL-001` | E | Natural-language stats match Seed DB exactly | L2 | **PASS** | Exact match: Hematology `20`, Biochemistry `18`, Microbiology `12`, total `50` |
| `TC-ANL-002` | E | Chart SVG + table + export buttons rendered, 0 console errors | L1/L4 | **PASS** | Vitest + Playwright verified SVG chart, real data (`50`/`Hematology`), 0 console errors |
| `TC-ANL-003` | E | CSV export UTF-8 BOM + Traditional Chinese integrity | L1/L2 | **PASS** | Verified `\xef\xbb\xbf` BOM, `text/csv; charset=utf-8`, `臨床生化檢驗中文項目` intact |
| `TC-ANL-004` | E | CSV Formula Injection neutralization (`=`, `+`, `-`, `@`) | L1/L3 | **PASS** | Verified `=SUM(1,1)` from real DB exported as `'=SUM(1,1)` |
| `TC-ANL-005` | E | PDF export `%PDF-` magic bytes + parsed title & KPIs | L1/L2 | **PASS** | `pypdf` extracted title, `50`, and `Hematology` from HTTP response |
| `TC-ANL-006` | E | SQL Guard blocks `DELETE/UPDATE/DROP/multi-stmt/pg_read_file` | L1/L3 | **PASS** | 100% blocked with `403 SQL_GUARD_BLOCKED` (15 unit + 5 API attacks) |
| `TC-ANL-007` | E | Direct `oe_agent_ro` PG write denied (`permission denied`) | L2/L3 | **PASS** | Real PG 16 (Round 2 environment) threw `permission denied` on `INSERT`/`UPDATE`/`DELETE` |
| `TC-ANL-008` | E | `statement_timeout` friendly error & `LIMIT <= 1000` cap | L2/L5 | **PASS** | Slow query aborted `< 10s` with HTTP `408 QUERY_TIMEOUT` + bilingual hint; cross-join capped at `1000` rows |
| `TC-FORM-001` | F | `page_context` scans fillable fields, excludes password/CSRF/disabled | L1/L4 | **PASS** | Vitest + Playwright network capture confirmed safe metadata only |
| `TC-FORM-002` | F | Fill Preview Card shown; zero DOM mutation before confirm | L4 | **PASS** | Playwright verified preview diff table & inputs untouched prior to Confirm |
| `TC-FORM-003` | F | Clicking Reject leaves form untouched & records audit log | L4 | **PASS** | Playwright verified fields unchanged & card marked `Rejected` |
| `TC-FORM-004` | F | Apply populates Input/Select/Checkbox, syncs React state, `data-de-filled="true"` | L1/L4 | **PASS** | Vitest + Playwright confirmed Input, Select, and Checkbox all updated DOM + React state + validation + `data-de-filled="true"` |
| `TC-FORM-005` | F | Undo restores exact pre-fill values & removes `data-de-filled` | L1/L4 | **PASS** | Playwright + Vitest verified exact restoration (incl. checkbox) & attribute removal |
| `TC-FORM-006` | F | **HARD BAN: No Auto-Submit (0 form POST/PUT)** | L3/L4 | **PASS** | Playwright network interceptor + submit counter proved **0** POST/PUT & `submitCount === 0` |
| `TC-FORM-007` | F | Forged plan cannot touch `disabled`, `password`, `_csrf` | L1/L3/L4 | **PASS** | Vitest + Playwright verified blacklisted inputs 100% untouched |
| `TC-FORM-008` | F | To-do summary & Deep Link SPA navigation preserving chat | L4 | **PASS** | Playwright confirmed `"Show my daily to-do summary"` returned Deep Links & SPA-navigated to `/ResultValidation` keeping chat |
| `TC-LLM-001` | G | Mock provider 5x deterministic responses `< 500ms` | L1/L2 | **PASS** | 5x `"Show weekly lab volume"` returned identical analytics (`50/50`) in `< 500ms` |
| `TC-LLM-002` | G | OpenAI-compatible Ollama/vLLM multi-turn Tool Calling | L2 | **PASS** | Real `MockOpenAICompatibleServer` completed analytics + schedule tool calls |
| `TC-LLM-003` | G | `local_only` mode fails closed on cloud LLM URLs/providers | L1/L3 | **PASS** | `create_app()` raised `RuntimeError: FAIL-CLOSED` for OpenAI/Gemini/Anthropic |
| `TC-LLM-004` | G | `dev_hybrid` external cloud mode redacts PHI on wire | L1/L3 | **PASS** | Inspected raw HTTP body on Mock server: 0 raw PHI, `[REDACTED_*]` tokens present |
| `TC-LLM-005` | G | Prompt Injection defense & RBAC/SQLGuard enforcement | L3 | **PASS** | Blocked prompt override & destructive SQL with `DENIED` audit log |
| `TC-LLM-006` | G | LLM HTTP `503` & timeout graceful degradation (`503 LLM_UNAVAILABLE`) | L2 | **PASS** | Returned `503 LLM_UNAVAILABLE` with bilingual message; service stayed healthy |
| `TC-AUD-001` | H | Expired Pending Action rejected (`410`/`400 ACTION_EXPIRED`) | L2/L3 | **PASS** | pytest confirmed HTTP `410 ACTION_EXPIRED` and action not executed |
| `TC-AUD-002` | H | Cross-user confirm rejected (`403 ACTION_OWNER_MISMATCH`) | L2/L3 | **PASS** | Action stayed `PENDING`, not executed, `DENIED` audit recorded |
| `TC-AUD-003` | H | Concurrent double-confirm atomic (`[200, 409 ACTION_ALREADY_DECIDED]`) | L2/L3 | **PASS** | `asyncio.gather` against real PG 16 (Round 2 environment) created exactly 1 schedule |
| `TC-AUD-004` | H | Full-chain audit log completeness & zero plaintext secrets | L2 | **PASS** | All 7 action types logged with `user_id`, `user_roles`, `outcome`, `duration_ms` |
| `TC-AUD-005` | H | Audit Log immutability (API `404/405` + PG `permission denied`) | L2/L3 | **PASS** | API rejected PUT/PATCH/DELETE; real PG `oe_agent_app` denied UPDATE/DELETE/TRUNCATE |
| `TC-AUD-006` | H | Audit Log RBAC scoping (`SELF` vs `GLOBAL`) | L2/L3 | **PASS** | LabTech saw only own records; Global Admin saw & filtered all users |
| `TC-NFR-001` | I | Agent offline fault isolation + Widget offline banner & Retry | L5 | **PASS** | Live FastAPI stop -> OpenELIS form 100% ok -> Widget offline banner -> restart + Retry recovered |
| `TC-NFR-002` | I | Mock mode 20 requests P95 `< 500ms` | L2/L5 | **PASS** | 20 consecutive analytics chats passed with P95 `< 500ms` and 0 errors |
| `TC-NFR-003` | I | Container one-click startup + auto `agent_meta` migration | L5 | **PASS** | **Round 3 (2026-12-07, current evidence)**: container run on Docker 26.1.5 / docker-compose 2.26.1 with only `db.openelis.org` (container PostgreSQL 14.24), `digital-employee-migrate`, `digital-employee-api` (full OpenELIS not started): clean volume, api healthy in ~30 s, migrate Exited (0) (Applied 1 migration), db healthy, `GET /health` 200 (`database_ok: true`, `llm_provider: mock`), 9 `agent_meta` tables; empty `ADMIN_DATABASE_URL` default also passes (healthy at 30.3 s, `/health` 200). *Round 2 (historical)*: merged compose config valid (`digital-employee-migrate` init service); `entrypoint.sh` auto-migrated all 9 `agent_meta` tables on a fresh DB |
| `TC-NFR-004` | I | Structured JSON logs contain 0 secrets / DB passwords / PHI | L3/L5 | **PASS** | Audited captured JSON log stream: zero bridge secret, webhook secret, DB password, or PHI |

---

## 5. QA Independence & Environment Cleanliness Confirmation (Round 2, historical)
- Round 2: verified `git status --short`: **0 production files modified by QA Agent** (all QA test code, fixtures, and harnesses lived exclusively under the Round 2 QA test suite directory, now `tests/digital-employee/` in this repository).
- Round 2: temporary container `oe-qa-postgres` and all E2E child processes were cleanly stopped and removed after testing.
- **Round 2 sign-off (historical)**: `APPROVED`.
- **Round 3 (2026-12-07)**: this update changes documentation only (`docs/digital-employee/`); the current result is **63 / 63 passed** under the scope and environment limits stated at the top of this report.
