# GST Reconciliation — Daily Sprint Plan
## Modular Monolith · FastAPI · Phase-by-Phase Build Order
**Version:** 1.0  
**Date:** March 29, 2026  
**Status:** Draft

---

## Overview

Each line item below is scoped to **one developer-day**: a focused, testable unit of work that produces a runnable or verifiable outcome by end of day. Days are numbered `Phase.Day` (e.g., `1.3` = Phase 1, Day 3).

| Phase | Days | Total Days |
|-------|------|-----------|
| Phase 1 — User Onboarding | 1.1 → 1.6 | 6 |
| Phase 2 — File Upload & Parsing | 2.1 → 2.7 | 7 |
| Phase 3 — Reconciliation Engine | 3.1 → 3.5 | 5 |
| Phase 4 — Reports & Dashboard | 4.1 → 4.5 | 5 |
| Phase 5 — Admin & Config | 5.1 → 5.4 | 4 |
| **Total** | | **27 days** |

---

---

# Phase 1 — User Onboarding & Authentication
### Goal: CA can register, log in, and manage client records before any file is uploaded.

---

## Day 1.1 — Project Scaffold + Core Infrastructure

**Outcome:** FastAPI app boots, connects to Postgres and Redis, returns `GET /health → 200`.

### Tasks
- [ ] Initialize project folder structure:
  ```
  app/
  ├── main.py
  ├── core/
  │   ├── __init__.py
  │   ├── config.py
  │   └── database.py
  └── modules/
  ```
- [ ] `core/config.py` — pydantic-settings `Settings` class:
  - `DATABASE_URL`, `SECRET_KEY`, `ALGORITHM`, `ACCESS_TOKEN_EXPIRE_MINUTES`
  - `REFRESH_TOKEN_EXPIRE_DAYS`, `REDIS_URL`, `UPLOAD_DIR`
  - Reads from `.env` file; `.env.example` committed to repo
- [ ] `core/database.py` — SQLAlchemy 2.x async engine + `AsyncSession` factory + `Base` declarative base
- [ ] `main.py` — FastAPI app factory; mount `GET /health` returning `{ status: "ok", db: "connected" }`
- [ ] `docker-compose.yml` — services: `postgres:15`, `redis:7`, `app` (with volume mounts)
- [ ] `requirements.txt` (or `pyproject.toml`) — pin all dependencies
- [ ] Alembic init: `alembic init alembic`; update `alembic/env.py` to use async engine and import `Base`

### Verifiable End-of-Day Check
```bash
# 1. Activate virtual environment
python -m venv .venv && .venv\Scripts\activate   # Windows
# source .venv/bin/activate                       # macOS/Linux

# 2. Install dependencies
pip install -r requirements.txt

# 3. Copy env and confirm Postgres + Redis are running locally
copy .env.example .env   # then confirm DATABASE_URL and REDIS_URL match your local services

# 4. Start the API
uvicorn app.main:app --reload

# 5. Verify
curl http://localhost:8000/health  # → {"status":"ok","db":"connected"}

# Note: unit tests are deferred — no pytest required at this stage
```

---

## Day 1.2 — SQLAlchemy Models + First Alembic Migration

**Outcome:** `ca_firms` and `clients` tables exist in Postgres with correct schema and constraints.

### Tasks
- [ ] `modules/auth/models.py` — `CaFirm` SQLAlchemy model:
  - `id` (UUID, server default `gen_random_uuid()`), `name`, `email` (unique), `hashed_password`
  - `threshold_limit` (Float, default 1.00), `fuzzy_matching_enabled` (Boolean, default True)
  - `is_admin` (Boolean, default False), `created_at` (server default `now()`)
- [ ] `modules/clients/models.py` — `Client` SQLAlchemy model:
  - `id`, `ca_firm_id` (FK → `ca_firms.id`, ON DELETE CASCADE), `name`, `gstin` (VARCHAR 15)
  - `is_active` (Boolean, default True), `created_at`
- [ ] Import both models into `alembic/env.py` target metadata
- [ ] Generate migration: `alembic revision --autogenerate -m "create_ca_firms_clients"`
- [ ] Review generated migration; add manually: `UNIQUE` on `ca_firms.email`, `CHECK` on `clients.gstin` length
- [ ] Run migration: `alembic upgrade head`

### Verifiable End-of-Day Check
```sql
-- connect to postgres and confirm:
\d ca_firms
\d clients
-- both tables exist with correct columns, FK, and unique constraint on email
```

---

## Day 1.3 — Security Helpers + Register + Login Endpoints

**Outcome:** `POST /auth/register` creates a CA firm; `POST /auth/login` returns a valid JWT access token.

### Tasks
- [ ] `core/security.py`:
  - `hash_password(plain: str) -> str` — bcrypt, rounds=12
  - `verify_password(plain: str, hashed: str) -> bool`
  - `create_access_token(data: dict, expires_delta: timedelta) -> str` — HS256 JWT
  - `decode_token(token: str) -> dict` — raises `HTTPException 401` on invalid/expired
- [ ] `modules/auth/schemas.py` — Pydantic v2 schemas:
  - `RegisterRequest` (name, email, password — min length 8), `LoginRequest`
  - `TokenResponse` (access_token, token_type, expires_in)
  - `RegisterResponse` (firm_id, name, email)
- [ ] `modules/auth/service.py`:
  - `register_firm(db, data)` — check email uniqueness → hash password → insert `CaFirm` → return firm
  - `authenticate_firm(db, email, password)` — lookup by email → verify password → return firm or None
- [ ] `modules/auth/router.py`:
  - `POST /auth/register` → `201` with `RegisterResponse`; `409` if email already exists
  - `POST /auth/login` → `200` with `TokenResponse` (access token only for now; refresh in Day 1.4)
- [ ] Mount `auth_router` in `main.py`

### Verifiable End-of-Day Check
```bash
# Register
curl -X POST /auth/register -d '{"name":"CA Test","email":"ca@test.com","password":"secure123"}'
# → 201 { firm_id, name, email }

# Login
curl -X POST /auth/login -d '{"email":"ca@test.com","password":"secure123"}'
# → 200 { access_token, token_type: "bearer", expires_in: 900 }

# Duplicate email
# → 409 Conflict
```

---

## Day 1.4 — Auth: Refresh Token + Logout + `get_current_firm` Dependency

**Outcome:** Full auth lifecycle works: login → get tokens → refresh → logout (token revoked).

### Tasks
- [ ] `core/redis_client.py` — async Redis client factory (via `redis.asyncio`)
- [ ] Update `core/security.py`:
  - `create_refresh_token(firm_id: UUID) -> str` — opaque UUID stored in Redis with TTL
  - `store_refresh_token(redis, token, firm_id, ttl_days)` — `SET refresh:{token} firm_id EX ttl`
  - `validate_refresh_token(redis, token) -> UUID | None` — `GET refresh:{token}`
  - `revoke_refresh_token(redis, token)` — `DEL refresh:{token}`
  - `add_to_blocklist(redis, jti: str, ttl)` — `SET blocklist:{jti} 1 EX ttl` (for logout)
  - `is_blocklisted(redis, jti: str) -> bool`
- [ ] Update `POST /auth/login` to also return `refresh_token`; store it in Redis
- [ ] Update `decode_token` to check JTI blocklist on every request
- [ ] `core/dependencies.py`:
  - `get_db()` — async session dependency
  - `get_redis()` — Redis connection dependency
  - `get_current_firm(token, db, redis)` — decode JWT → check blocklist → load `CaFirm` from DB → return
- [ ] `modules/auth/router.py` additions:
  - `POST /auth/refresh` — validate refresh token from Redis → issue new access token → rotate refresh token
  - `POST /auth/logout` — add access token JTI to blocklist → revoke refresh token
- [ ] Rate-limit `POST /auth/login`: max 10 requests/minute per IP (use `slowapi` or `fastapi-limiter`)

### Verifiable End-of-Day Check
```bash
# Full cycle: register → login → use access token → refresh → logout → verify old token rejected
# Expired/revoked access token → 401
# Repeated login attempts > 10/min → 429
```

---

## Day 1.5 — Firm Profile Endpoints + Client CRUD

**Outcome:** Authenticated CA can read/update their firm profile and fully manage client data records.

### Tasks
- [ ] `modules/firms/schemas.py` — `FirmProfile`, `FirmUpdateRequest`
- [ ] `modules/firms/service.py` — `get_firm_by_id`, `update_firm`
- [ ] `modules/firms/router.py`:
  - `GET /firms/me` — returns firm profile for current authenticated CA
  - `PATCH /firms/me` — update name or email (re-check email uniqueness on change)
- [ ] `modules/clients/schemas.py` — `ClientCreateRequest` (name, gstin), `ClientResponse`, `ClientUpdateRequest`
- [ ] `modules/clients/service.py`:
  - `create_client(db, ca_firm_id, data)` — validate GSTIN regex → insert
  - `list_clients(db, ca_firm_id)` — filter by `ca_firm_id` AND `is_active=True`
  - `get_client(db, client_id, ca_firm_id)` — fetch + assert ownership → `404` if not found, `403` if wrong firm
  - `update_client(db, client_id, ca_firm_id, data)` — ownership check → update
  - `delete_client(db, client_id, ca_firm_id)` — ownership check → set `is_active=False`
- [ ] `modules/clients/router.py`:
  - `POST /clients` → `201`, `GET /clients` → list, `GET /clients/{id}` → detail
  - `PATCH /clients/{id}` → update, `DELETE /clients/{id}` → soft-delete `204`
- [ ] GSTIN validation: regex `^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}$` as Pydantic validator
- [ ] Mount `firms_router` and `clients_router` in `main.py`

### Verifiable End-of-Day Check
```bash
# GET /firms/me with valid JWT → firm profile
# POST /clients → 201; GET /clients → list; PATCH /clients/{id} → updated; DELETE → 204
# GET /clients/{id} with different firm's JWT → 403
# POST /clients with invalid GSTIN → 422 with descriptive error
```

---

## Day 1.6 — Phase 1 Tests

**Outcome:** All Phase 1 acceptance criteria pass as automated tests.

### Tasks
- [ ] `tests/conftest.py` — pytest-asyncio fixtures: `test_db` (isolated test DB), `test_client` (httpx `AsyncClient`), `test_redis`
- [ ] `tests/phase1/test_auth.py`:
  - `test_register_success` → 201
  - `test_register_duplicate_email` → 409
  - `test_login_success` → 200 with tokens
  - `test_login_wrong_password` → 401
  - `test_access_token_works` → 200 on protected route
  - `test_expired_access_token` → 401
  - `test_refresh_token_rotates` → new access token issued, old refresh invalid
  - `test_logout_blocks_token` → access token rejected after logout
- [ ] `tests/phase1/test_clients.py`:
  - `test_create_client_valid_gstin` → 201
  - `test_create_client_invalid_gstin` → 422
  - `test_list_clients_scoped_to_firm` → only own clients returned
  - `test_idor_get_other_firm_client` → 403
  - `test_idor_patch_other_firm_client` → 403
  - `test_soft_delete_client` → 204; subsequent GET returns 404
- [ ] Run all tests: `pytest tests/phase1/ -v`
- [ ] All 6 acceptance criteria checked off in [GST_Reconciliation_Phases.md](GST_Reconciliation_Phases.md)

### Verifiable End-of-Day Check
```bash
pytest tests/phase1/ -v --tb=short
# All tests GREEN; 0 failures
```

---
---

# Phase 2 — File Upload & Async Parsing
### Goal: CA uploads both Excel files per client; both are parsed asynchronously and stored in the Ghost Table.

---

## Day 2.1 — Celery Setup + Storage Abstraction

**Outcome:** Celery worker starts, picks up a dummy task from Redis, and completes it successfully.

### Tasks
- [ ] `core/celery_app.py` — Celery app factory:
  - Broker: `REDIS_URL`; Result backend: `REDIS_URL`; serializer: `json`
  - Task routes: `parser.*` → queue `parsing`; `reconciliation.*` → queue `reconciliation`
- [ ] Add a `Procfile` so all local processes can be started with one command (optional, `honcho` / `foreman`):
  ```
  web:    uvicorn app.main:app --reload --port 8000
  worker: celery -A app.core.celery_app worker -Q parsing,reconciliation --loglevel=info
  ```
- [ ] `core/storage.py` — file storage abstraction:
  - `save_upload(file_bytes: bytes, filename: str, ca_firm_id: UUID, client_id: UUID) -> str` — saves to `UPLOAD_DIR/{ca_firm_id}/{client_id}/{uuid}_{filename}`; returns relative path
  - `load_upload(path: str) -> bytes` — reads file bytes from storage path
  - Both functions validate paths are within `UPLOAD_DIR` to prevent path traversal
- [ ] `modules/parser/tasks.py` — placeholder `debug_task` that logs `"Celery is working"` and returns `True`
- [ ] Verify worker picks up task via Celery CLI or `celery -A app.core.celery_app inspect active`

### Verifiable End-of-Day Check
```bash
# In one terminal — start the Celery worker
celery -A app.core.celery_app worker -Q parsing,reconciliation --loglevel=info

# In another terminal — trigger the debug task
python -c "from app.modules.parser.tasks import debug_task; debug_task.delay()"

# Worker terminal should print: "Celery is working"
# Task state in Redis: SUCCESS
```

---

## Day 2.2 — UploadJob Model + Upload Endpoint (202 Response)

**Outcome:** `POST /reconciliation/upload` stores the file and returns `202` with a `job_id` within 2 seconds. No parsing yet.

### Tasks
- [ ] `modules/uploads/models.py` — `UploadJob` SQLAlchemy model (all columns per schema in Phases doc)
- [ ] Alembic migration: `0002_create_upload_jobs.py`
- [ ] `modules/uploads/schemas.py` — `UploadResponse` (job_id, status, poll_url), `JobStatusResponse`
- [ ] `modules/uploads/service.py`:
  - `check_duplicate_upload(db, client_id, period, upload_type) -> bool`
  - `create_upload_job(db, ca_firm_id, client_id, upload_type, period, file_path) -> UploadJob`
- [ ] `modules/uploads/router.py` — `POST /reconciliation/upload`:
  - Authenticate CA; verify `client_id` belongs to current firm
  - Validate file MIME type (`application/vnd.openxmlformats...` or `application/vnd.ms-excel`)
  - Validate file size ≤ 10 MB
  - Check for duplicate upload; return `409` unless `is_reupload=true`
  - Save file via `storage.save_upload()`
  - Create `UploadJob` (status=PENDING)
  - Return `202` with `{ job_id, status: "PENDING", poll_url: "/jobs/{job_id}/status" }`
  - (Task enqueue wired up in Day 2.5)

### Verifiable End-of-Day Check
```bash
curl -X POST /reconciliation/upload \
  -H "Authorization: Bearer <token>" \
  -F "file=@sample.xlsx" \
  -F "client_id=<uuid>" \
  -F "upload_type=BOOKS" \
  -F "period=2026-03"
# → 202 { job_id, status: "PENDING", poll_url }
# File exists on disk; upload_jobs row in DB with status=PENDING
```

---

## Day 2.3 — InvoiceLedger Model + Migration + Indexes

**Outcome:** `invoice_ledger` table exists with all columns and all three performance indexes.

### Tasks
- [ ] `modules/reconciliation/models.py` — `InvoiceLedger` SQLAlchemy model (all columns per schema)
- [ ] Alembic migration `0003_create_invoice_ledger.py`:
  - Table creation
  - Explicit `CREATE INDEX` statements for all three indexes:
    ```sql
    idx_ledger_client_status
    idx_ledger_match_key
    idx_ledger_client_source_period
    ```
- [ ] Run migration; verify indexes exist via `\di` in psql
- [ ] `modules/reconciliation/schemas.py` — `InvoiceLedgerRecord` Pydantic schema for API responses

### Verifiable End-of-Day Check
```sql
\d invoice_ledger       -- all columns present
\di invoice_ledger*     -- 3 indexes present
EXPLAIN SELECT * FROM invoice_ledger WHERE client_id = '...' AND status = 'UNMATCHED';
-- → Index Scan using idx_ledger_client_status
```

---

## Day 2.4 — Normalizer + Column Validator (Unit-Tested in Isolation)

**Outcome:** `normalize_invoice_number` and column validation logic are fully tested pure functions, independent of any DB or HTTP layer.

### Tasks
- [ ] `modules/parser/normalizer.py`:
  ```python
  def normalize_invoice_number(raw: str) -> str:
      step1 = re.sub(r'[^A-Za-z0-9]', '', raw).upper()
      return step1.lstrip('0') or '0'
  ```
- [ ] `modules/parser/validator.py`:
  - `BOOKS_REQUIRED_COLUMNS` — list of mandatory column names for Purchase Register
  - `PORTAL_REQUIRED_COLUMNS` — list of mandatory column names for GSTR-2B
  - `validate_columns(df: DataFrame, upload_type: str) -> list[str]` — returns list of missing column names (empty = valid)
  - `validate_gstin(gstin: str) -> bool` — regex check
  - `parse_period_from_df(df: DataFrame) -> str | None` — attempt to infer `YYYY-MM` from file data
- [ ] `tests/phase2/test_normalizer.py` — test all cases from the spec table plus edge cases:
  - `ABC/123/01234` → `ABC12301234`
  - `INV-2024-00567` → `INV202400567`
  - `01234` → `1234`
  - `000` → `0`
  - Empty string → `0`
  - Already clean string → unchanged
  - Mixed case → uppercased
- [ ] `tests/phase2/test_validator.py` — missing columns, extra columns, GSTIN format edge cases

### Verifiable End-of-Day Check
```bash
pytest tests/phase2/test_normalizer.py tests/phase2/test_validator.py -v
# All GREEN; normalizer and validator work in total isolation
```

---

## Day 2.5 — `FileParserTask` Celery Task

**Outcome:** Uploading a valid Excel file results in all rows appearing in `invoice_ledger` with `status=UNMATCHED` and correct normalized invoice numbers.

### Tasks
- [ ] `modules/parser/tasks.py` — `FileParserTask`:
  ```
  @celery_app.task(bind=True, name="parser.parse_and_store", max_retries=3)
  def parse_and_store(self, job_id: str, file_path: str):
  ```
  - Load file bytes from storage
  - `pd.read_excel()` → DataFrame
  - Validate columns; on failure → UPDATE job(status=FAILED, error_message) → PUBLISH failed event → return
  - For each row: normalize invoice number, validate GSTIN, build `InvoiceLedger` dict
  - BULK INSERT (`session.execute(insert(InvoiceLedger), rows_list)`) — do not use per-row inserts
  - UPDATE `upload_job` (status=PROCESSING, rows_parsed=N)
  - Enqueue `MatchingEngineTask` (placeholder for now: just logs `"Ready for matching"`)
  - On unhandled exception: `self.retry(exc=exc, countdown=30)` up to `max_retries`
- [ ] Wire task enqueue into `POST /reconciliation/upload` (after 202 response dispatched)
- [ ] `GET /jobs/{job_id}/status` endpoint — query `upload_jobs` + Celery result backend; return full status response

### Verifiable End-of-Day Check
```bash
# Upload a 100-row BOOKS Excel → 202
# Poll /jobs/{job_id}/status → transitions PENDING → PROCESSING → COMPLETED
# Check DB: SELECT COUNT(*) FROM invoice_ledger WHERE upload_job_id = '{job_id}';
# → 100 rows, all status=UNMATCHED, normalized_invoice_number correctly set
```

---

## Day 2.6 — WebSocket Job Progress + Duplicate Upload Guard

**Outcome:** CA can open a WebSocket and receive live progress and completion events. Duplicate upload correctly rejected.

### Tasks
- [ ] `modules/uploads/router.py` additions — `WS /ws/{job_id}`:
  - Authenticate via token in query string (`?token=...`) since WebSocket headers are limited
  - Verify `job_id` belongs to current firm (no IDOR)
  - Subscribe to Redis pub/sub channel `job:{job_id}`
  - Forward messages to WebSocket client; close on `completed` or `failed` event
- [ ] Update `FileParserTask` to publish progress events to Redis:
  - Every 500 rows processed: `PUBLISH job:{job_id} {"event":"progress","pct":N,"rows_parsed":N}`
  - On completion: `PUBLISH job:{job_id} {"event":"completed","summary":{...}}`
  - On failure: `PUBLISH job:{job_id} {"event":"failed","error":"..."}`
- [ ] Test duplicate upload scenario manually:
  - Upload BOOKS for client X, period 2026-03 → 202
  - Upload BOOKS for client X, period 2026-03 again → 409
  - Upload with `is_reupload=true` → 202

### Verifiable End-of-Day Check
```python
# WebSocket test (wscat or pytest-asyncio):
# ws connect to /ws/{job_id}?token=...
# → receive {"event":"progress","pct":10,...}
# → receive {"event":"completed","summary":{...}}
# Duplicate upload → 409 {"error":"DUPLICATE_UPLOAD"}
```

---

## Day 2.7 — Phase 2 Tests

**Outcome:** All Phase 2 acceptance criteria pass as automated tests.

### Tasks
- [ ] `tests/phase2/test_upload.py`:
  - `test_upload_valid_books_file` → 202 with job_id
  - `test_upload_missing_column` → 400 with column list
  - `test_upload_invalid_mime_type` → 415
  - `test_upload_file_too_large` → 413
  - `test_upload_duplicate_rejected` → 409
  - `test_upload_reupload_flag_accepted` → 202
  - `test_client_not_owned_by_firm` → 403
- [ ] `tests/phase2/test_job_status.py`:
  - `test_poll_job_status_pending_to_completed`
  - `test_job_status_wrong_firm` → 403
- [ ] `tests/phase2/test_parser_task.py` (unit test with mocked DB):
  - `test_all_rows_inserted_as_unmatched`
  - `test_normalized_invoice_numbers_correct`
  - `test_failed_job_on_bad_file`
- [ ] Performance test: assert 10,000-row file completes within 60 seconds
- [ ] Run: `pytest tests/phase2/ -v`

### Verifiable End-of-Day Check
```bash
pytest tests/phase2/ -v --tb=short
# All GREEN; P2-AC1 through P2-AC7 checked off
```

---
---

# Phase 3 — Reconciliation Engine
### Goal: Matching engine resolves BOOKS vs PORTAL records across all periods, logs every match decision.

---

## Day 3.1 — ReconciliationLog Model + Migration

**Outcome:** `reconciliation_log` table exists; `MatchingEngineTask` placeholder is wired into the task chain.

### Tasks
- [ ] `modules/reconciliation/models.py` — add `ReconciliationLog` SQLAlchemy model (all columns per schema)
- [ ] Alembic migration `0004_create_reconciliation_log.py`
- [ ] Add index: `reconciliation_log(client_id, matched_by_job_id)`
- [ ] `modules/reconciliation/schemas.py` — `ReconciliationLogRecord` Pydantic schema
- [ ] Replace placeholder `MatchingEngineTask` stub from Day 2.5 with a real task skeleton that:
  - Accepts `job_id` and `client_id`
  - Queries all `UNMATCHED` + `PARTIAL_MATCH` BOOKS records for `client_id`
  - Logs count and returns (matching logic in Day 3.2)

### Verifiable End-of-Day Check
```sql
\d reconciliation_log   -- all columns present
-- After a parse job: MatchingEngineTask runs, logs "Found N UNMATCHED records"
```

---

## Day 3.2 — Pure Matching Engine (No DB, Unit-Testable)

**Outcome:** `engine.py` correctly classifies all match scenarios given in-memory data; fully tested.

### Tasks
- [ ] `modules/reconciliation/engine.py` — pure function:
  ```python
  def match_records(
      books: list[InvoiceLedgerRow],
      portal: list[InvoiceLedgerRow],
      threshold: float
  ) -> list[MatchResult]
  ```
  - Build lookup dict: `{(normalized_inv_no, supplier_gstin): portal_record}` from PORTAL list
  - For each BOOKS record: lookup → compare amounts → classify
  - Returns list of `MatchResult(books_id, portal_id, match_type, amount_diff, is_cross_period)`
  - BOOKS records with no portal counterpart → omitted from results (stay UNMATCHED)
- [ ] `tests/phase3/test_engine.py`:
  - `test_exact_match` → FULLY_MATCHED, diff=0
  - `test_partial_match_within_threshold` → PARTIAL_MATCH
  - `test_mismatch_exceeds_threshold` → MISMATCHED
  - `test_no_portal_counterpart` → not in results
  - `test_cross_period_flag_set` → `is_cross_period=True` when periods differ
  - `test_same_period_flag_not_set` → `is_cross_period=False`
  - `test_threshold_boundary_exact_equal` → PARTIAL (diff == threshold)
  - `test_threshold_boundary_one_paisa_over` → MISMATCHED

### Verifiable End-of-Day Check
```bash
pytest tests/phase3/test_engine.py -v
# All 8 tests GREEN; engine.py has zero DB imports
```

---

## Day 3.3 — Cross-Period Matching + ALL-Periods Query

**Outcome:** `MatchingEngineTask` correctly queries records across all historical periods, not just the current upload period.

### Tasks
- [ ] `modules/reconciliation/tasks.py` — `MatchingEngineTask` DB query layer:
  - Query 1: all UNMATCHED + PARTIAL_MATCH **BOOKS** records for `client_id` (no period filter)
  - Query 2: all PORTAL records for `client_id` with `status != FULLY_MATCHED` (no period filter)
  - Pass both lists to `engine.match_records(books, portal, threshold)`
  - Retrieve `ca_firm.threshold_limit` from DB before calling engine
- [ ] After engine returns results:
  - Batch UPDATE `invoice_ledger.status` for all matched records (single UPDATE per status bucket)
  - Batch INSERT `reconciliation_log` rows (single bulk insert)
- [ ] Ensure all DB operations inside a single transaction; rollback on failure
- [ ] `tests/phase3/test_cross_period.py`:
  - Setup: insert BOOKS record period=2026-01, PORTAL record period=2026-03 with same match key
  - Run task → verify both records FULLY_MATCHED, `is_cross_period=True` in log

### Verifiable End-of-Day Check
```bash
pytest tests/phase3/test_cross_period.py -v
# Cross-period match resolves correctly
# SELECT * FROM reconciliation_log WHERE is_cross_period = true; -- returns row
```

---

## Day 3.4 — Task Completion Events + UNMATCHED Re-evaluation

**Outcome:** After matching, `upload_job` is marked COMPLETED, a Redis event is published, and re-uploading a PORTAL file re-evaluates previously UNMATCHED BOOKS records.

### Tasks
- [ ] End of `MatchingEngineTask`:
  - Count total matched records
  - `UPDATE upload_jobs SET status=COMPLETED, completed_at=now(), rows_matched=N WHERE id=job_id`
  - `PUBLISH job:{job_id} {"event":"completed","summary":{"fully_matched":N,"partial_match":N,"mismatched":N,"unmatched":N}}`
- [ ] On task exception:
  - `UPDATE upload_jobs SET status=FAILED, error_message=str(exc)`
  - `PUBLISH job:{job_id} {"event":"failed","error":str(exc)}`
- [ ] `tests/phase3/test_re_evaluation.py`:
  - Upload BOOKS with invoice X → stays UNMATCHED (no portal data)
  - Upload PORTAL with matching invoice X → re-run engine → BOOKS record now FULLY_MATCHED
  - Verify `reconciliation_log` row created for this match

### Verifiable End-of-Day Check
```bash
pytest tests/phase3/test_re_evaluation.py -v
# Previously UNMATCHED record resolves after PORTAL upload
# upload_job.status = COMPLETED; rows_matched updated
```

---

## Day 3.5 — Phase 3 Tests

**Outcome:** All Phase 3 acceptance criteria pass as automated tests.

### Tasks
- [ ] `tests/phase3/test_matching_integration.py` — end-to-end through full task chain:
  - `test_P3_AC1_fully_matched`
  - `test_P3_AC2_partial_match`
  - `test_P3_AC3_mismatched`
  - `test_P3_AC4_unmatched_stays_unmatched`
  - `test_P3_AC5_cross_period_flag`
  - `test_P3_AC6_re_evaluation_on_new_upload`
  - `test_P3_AC7_matched_by_job_id_correct`
- [ ] Confirm no record is ever deleted from `invoice_ledger` (only `status` changes)
- [ ] Run: `pytest tests/phase3/ -v`

### Verifiable End-of-Day Check
```bash
pytest tests/phase3/ -v --tb=short
# All GREEN; P3-AC1 through P3-AC7 checked off
```

---
---

# Phase 4 — Reports & Dashboard
### Goal: CA can view summary statistics and download a ready-to-share Excel reconciliation report.

---

## Day 4.1 — Reconciliation Summary API

**Outcome:** `GET /reconciliation/summary` returns accurate aggregated counts and ITC figures.

### Tasks
- [ ] `modules/reports/service.py` — `get_summary(db, client_id, period, ca_firm_id)`:
  - Single SQL query with conditional aggregates (avoid N+1):
    ```sql
    SELECT
      COUNT(*) FILTER (WHERE source_type='BOOKS') AS total_books,
      COUNT(*) FILTER (WHERE source_type='PORTAL') AS total_portal,
      COUNT(*) FILTER (WHERE status='FULLY_MATCHED' AND source_type='BOOKS') AS fully_matched,
      SUM(taxable_amount) FILTER (WHERE status='FULLY_MATCHED' AND source_type='BOOKS') AS itc_claimable,
      ...
    FROM invoice_ledger WHERE client_id=? AND period=?
    ```
  - Second query for `cross_period_matches`: count from `reconciliation_log` WHERE `is_cross_period=true`
  - Verify `ca_firm_id` owns the `client_id` before querying
- [ ] `modules/reports/schemas.py` — `SummaryResponse` Pydantic schema
- [ ] `modules/reports/router.py` — `GET /reconciliation/summary`

### Verifiable End-of-Day Check
```bash
# After a completed reconciliation run:
curl /reconciliation/summary?client_id=...&period=2026-03
# → correct counts matching actual invoice_ledger rows
```

---

## Day 4.2 — Records Listing with Pagination + Filters

**Outcome:** CA can page through individual ledger records filtered by status.

### Tasks
- [ ] `modules/reports/service.py` — `get_records(db, client_id, period, status, page, page_size, ca_firm_id)`:
  - Build SQLAlchemy query with optional `status` filter and `period` filter
  - Pagination: `OFFSET (page-1)*page_size LIMIT page_size`
  - Count query for `total`
  - Enforce max `page_size = 100`
  - Ownership check before querying
- [ ] `modules/reports/router.py` additions — `GET /reconciliation/records`
- [ ] `tests/phase4/test_records.py`:
  - `test_pagination_correct_page_size`
  - `test_filter_by_status`
  - `test_page_size_capped_at_100`
  - `test_wrong_firm_returns_403`

### Verifiable End-of-Day Check
```bash
GET /reconciliation/records?client_id=...&status=UNMATCHED&page=1&page_size=10
# → { total: N, page: 1, data: [ 10 records ] }
```

---

## Day 4.3 — Excel Report Builder (4-Sheet Structure)

**Outcome:** `build_excel_report()` produces a correctly structured `.xlsx` file in memory.

### Tasks
- [ ] `modules/reports/excel_builder.py` — `build_excel_report(data: ReportData) -> bytes`:
  - Uses `openpyxl.Workbook()` (in-memory, no temp file)
  - **Sheet 1 — Fully Matched:** BOOKS rows + joined PORTAL columns; include `period_books`, `period_portal`, `is_cross_period`
  - **Sheet 2 — Partial Matches:** rows from `reconciliation_log` (PARTIAL_MATCH); include `amount_difference` column
  - **Sheet 3 — Unmatched (Books only):** BOOKS rows with `status=UNMATCHED` or `MISMATCHED`
  - **Sheet 4 — Unmatched (Portal only):** PORTAL rows with `status=UNMATCHED` or `MISMATCHED`
  - Header row styled (bold, background color), column widths auto-sized
  - Returns `workbook.save(BytesIO())` bytes
- [ ] `modules/reports/service.py` — `get_report_data(db, client_id, period, ca_firm_id)` — queries all data needed for all 4 sheets
- [ ] `tests/phase4/test_excel_builder.py`:
  - `test_four_sheets_present`
  - `test_fully_matched_sheet_correct_columns`
  - `test_partial_match_has_amount_difference_column`
  - `test_empty_sheet_has_headers_not_zero_rows`

### Verifiable End-of-Day Check
```bash
pytest tests/phase4/test_excel_builder.py -v
# Open generated file in Excel; manually verify 4 sheets
```

---

## Day 4.4 — Report Download Endpoint

**Outcome:** `GET /reconciliation/report/download` returns the Excel file as a binary download with correct headers.

### Tasks
- [ ] `modules/reports/router.py` additions — `GET /reconciliation/report/download`:
  - Authenticate and verify `client_id` ownership
  - Call `get_report_data()` then `build_excel_report()`
  - Return `StreamingResponse(BytesIO(excel_bytes), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")`
  - Set `Content-Disposition: attachment; filename="reconciliation_{client_name}_{period}.xlsx"`
- [ ] `tests/phase4/test_download.py`:
  - `test_download_returns_xlsx_content_type`
  - `test_download_wrong_firm_returns_403`
  - `test_download_filename_contains_period`

### Verifiable End-of-Day Check
```bash
curl -o report.xlsx "http://localhost:8000/reconciliation/report/download?client_id=...&period=2026-03" \
  -H "Authorization: Bearer <token>"
# report.xlsx opens in Excel with 4 sheets and correct data
```

---

## Day 4.5 — Phase 4 Tests

**Outcome:** All Phase 4 acceptance criteria pass as automated tests.

### Tasks
- [ ] `tests/phase4/test_summary.py`:
  - `test_P4_AC1_summary_counts_accurate`
  - `test_P4_AC2_itc_claimable_sum_correct`
- [ ] `tests/phase4/test_records.py` — P4-AC3 pagination
- [ ] `tests/phase4/test_download.py` — P4-AC4, P4-AC5
- [ ] Run: `pytest tests/phase4/ -v`

### Verifiable End-of-Day Check
```bash
pytest tests/phase4/ -v --tb=short
# All GREEN; P4-AC1 through P4-AC5 checked off
```

---
---

# Phase 5 — Admin & Configuration
### Goal: Admin can manage CA firms, tune matching thresholds, and monitor system health.

---

## Day 5.1 — Admin Flag + `require_admin` Dependency + Migration

**Outcome:** Routes decorated with `require_admin` return `403` for non-admin JWTs.

### Tasks
- [ ] Alembic migration `0005_add_is_admin_to_ca_firms.py`:
  - `ALTER TABLE ca_firms ADD COLUMN is_admin BOOLEAN NOT NULL DEFAULT false`
  - Seed one admin user via migration data (or provide a CLI command)
- [ ] `modules/admin/dependencies.py` — `require_admin(current_firm = Depends(get_current_firm))`:
  - Raises `HTTPException 403` if `current_firm.is_admin == False`
- [ ] `tests/phase5/test_admin_auth.py`:
  - `test_non_admin_gets_403_on_admin_route`
  - `test_admin_gets_200_on_admin_route`

### Verifiable End-of-Day Check
```bash
pytest tests/phase5/test_admin_auth.py -v
# Non-admin → 403; Admin → 200
```

---

## Day 5.2 — Firm Settings + Job Monitoring Endpoints

**Outcome:** Admin can update a firm's threshold and list/inspect jobs across all firms.

### Tasks
- [ ] `modules/admin/router.py`:
  - `PATCH /firms/{firm_id}/settings` — update `threshold_limit` and `fuzzy_matching_enabled`; protected by `require_admin`
  - `GET /admin/firms` — list all CA firms (id, name, email, threshold, created_at)
  - `DELETE /admin/firms/{firm_id}` — soft-deactivate (add `is_active` column to `ca_firms` if not already present)
  - `GET /admin/jobs` — list all jobs with optional filters: `status`, `ca_firm_id`, `date_from`, `date_to`; paginated
  - `GET /admin/jobs/{job_id}` — full job detail including `error_message` and Celery task state
- [ ] `modules/admin/schemas.py` — `FirmSettingsUpdate`, `AdminJobListResponse`

### Verifiable End-of-Day Check
```bash
# PATCH /firms/{id}/settings → { updated: true }
# SELECT threshold_limit FROM ca_firms WHERE id='{id}'; -- new value
# GET /admin/jobs → paginated list across all firms
```

---

## Day 5.3 — Health Endpoint + Threshold Integration Test

**Outcome:** `/admin/health` accurately reflects system state; updated threshold affects the next reconciliation run.

### Tasks
- [ ] `modules/admin/router.py` additions — `GET /admin/health`:
  - Ping PostgreSQL: `SELECT 1`
  - Ping Redis: `redis.ping()`
  - Query Celery worker count via `celery_app.control.inspect().active()`
  - Return:
    ```json
    {
      "postgres": "ok" | "error",
      "redis": "ok" | "error",
      "celery_workers": N,
      "status": "healthy" | "degraded"
    }
    ```
  - Returns `200` even when degraded (caller checks `status` field); never `500` from health route
- [ ] `tests/phase5/test_threshold_integration.py`:
  - Set firm `threshold_limit = 0.50`
  - Upload BOOKS + PORTAL where amount diff = 0.75 → expect `MISMATCHED`
  - Update threshold to `1.00` via `PATCH /firms/{id}/settings`
  - Upload new PORTAL file → expect `PARTIAL_MATCH` (re-evaluation picks up new threshold)

### Verifiable End-of-Day Check
```bash
curl /admin/health -H "Authorization: Bearer <admin_token>"
# → {"postgres":"ok","redis":"ok","celery_workers":1,"status":"healthy"}

pytest tests/phase5/test_threshold_integration.py -v
```

---

## Day 5.4 — Phase 5 Tests + Full System Smoke Test

**Outcome:** All Phase 5 acceptance criteria pass; full end-to-end smoke test from register to report download passes.

### Tasks
- [ ] `tests/phase5/test_admin.py`:
  - `test_P5_AC1_non_admin_403`
  - `test_P5_AC2_threshold_update_affects_next_run`
  - `test_P5_AC3_admin_job_list_all_firms`
  - `test_P5_AC4_health_degraded_when_redis_down` (monkeypatch Redis)
- [ ] `tests/smoke_test.py` — full user journey:
  1. Register CA firm
  2. Login
  3. Create client
  4. Upload BOOKS Excel
  5. Upload PORTAL Excel
  6. Wait for job COMPLETED
  7. GET /reconciliation/summary → counts > 0
  8. GET /reconciliation/report/download → valid .xlsx
- [ ] Run: `pytest tests/ -v`
- [ ] Update all acceptance-criteria checkboxes in [GST_Reconciliation_Phases.md](GST_Reconciliation_Phases.md)

### Verifiable End-of-Day Check
```bash
pytest tests/ -v --tb=short
# All phases GREEN; smoke test GREEN
```

---
---

## Full Sprint Calendar

```
Week 1   Mon  1.1  Scaffold + Docker + Health
         Tue  1.2  Models + Migration
         Wed  1.3  Register + Login
         Thu  1.4  Refresh + Logout + Dependencies
         Fri  1.5  Firm Profile + Client CRUD

Week 2   Mon  1.6  Phase 1 Tests
         Tue  2.1  Celery + Storage
         Wed  2.2  Upload Endpoint (202)
         Thu  2.3  InvoiceLedger + Indexes
         Fri  2.4  Normalizer + Validator (pure, tested)

Week 3   Mon  2.5  FileParserTask
         Tue  2.6  WebSocket + Duplicate Guard
         Wed  2.7  Phase 2 Tests
         Thu  3.1  ReconciliationLog Model
         Fri  3.2  Pure Matching Engine

Week 4   Mon  3.3  Cross-Period Matching
         Tue  3.4  Completion Events + Re-evaluation
         Wed  3.5  Phase 3 Tests
         Thu  4.1  Summary API
         Fri  4.2  Records Listing + Pagination

Week 5   Mon  4.3  Excel Builder
         Tue  4.4  Download Endpoint
         Wed  4.5  Phase 4 Tests
         Thu  5.1  Admin Flag + Dependency
         Fri  5.2  Firm Settings + Job Monitoring

Week 6   Mon  5.3  Health Endpoint + Threshold Integration
         Tue  5.4  Phase 5 Tests + Full Smoke Test
```

**Total: 27 developer-days across 6 weeks (1 developer).**

---

*Start with Day 1.1. Each day's "Verifiable End-of-Day Check" is the definition of done for that day's work.*
