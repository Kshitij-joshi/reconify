# GST Reconciliation — Phased Implementation Plan
## Architecture: Modular Monolith (FastAPI)
**Version:** 1.0  
**Date:** March 29, 2026  
**Status:** Draft

---

## Architecture Philosophy — Modular Monolith

The application is built as a **modular monolith**: a single deployable FastAPI application internally organized into self-contained modules. Each module owns its models, routes, services, and schemas. Modules communicate through internal Python imports — not HTTP. This avoids the operational overhead of microservices while keeping boundaries clean enough to extract individual modules into services later if needed.

```
app/
├── main.py                    # FastAPI app factory, mounts all routers
├── core/                      # Shared: config, database, security, celery
├── modules/
│   ├── auth/                  # Phase 1 — Auth & onboarding
│   ├── firms/                 # Phase 1 — CA Firm management
│   ├── clients/               # Phase 1 — Client / GSTIN management
│   ├── uploads/               # Phase 2 — File upload & job tracking
│   ├── parser/                # Phase 2 — Celery: FileParserTask
│   ├── reconciliation/        # Phase 3 — Celery: MatchingEngineTask + ledger
│   ├── reports/               # Phase 4 — Summary, records listing, Excel export
│   └── admin/                 # Phase 5 — Admin dashboard, firm settings
└── tests/
    ├── phase1/
    ├── phase2/
    ├── phase3/
    ├── phase4/
    └── phase5/
```

---

## Phase Overview

| Phase | Name | Core Deliverable | Depends On |
|-------|------|-----------------|------------|
| 1 | User Onboarding | CA Firm registration, login, client management | — |
| 2 | File Upload & Parsing | Excel ingestion, async jobs, Ghost Table population | Phase 1 |
| 3 | Reconciliation Engine | Matching logic, cross-period, status updates | Phase 2 |
| 4 | Reports & Dashboard | Summary API, Excel export, records listing | Phase 3 |
| 5 | Admin & Config | Firm settings, threshold tuning, job monitoring | All |

---

---

# Phase 1 — User Onboarding & Authentication

**Goal:** A CA can register their firm, log in, and manage their client records (business entities / GSTINs) before any file is uploaded. **Only CAs are system users.** Clients (business owners) are data records that the CA manages — they have no login and no interaction with this application.

---

## Modules Built in Phase 1

- `modules/auth/` — Registration, login, JWT issuance, token refresh (CA-only)
- `modules/firms/` — CA Firm profile, settings stub (threshold, fuzzy flag)
- `modules/clients/` — CRUD for Client data records (business name + GSTIN) under a firm; these are **not** user accounts
- `core/` — Database connection (SQLAlchemy + Alembic), config (pydantic-settings), security helpers

---

## Database Tables (Phase 1)

### `ca_firms`
| Column | Type | Notes |
|--------|------|-------|
| `id` | UUID PK | pgcrypto `gen_random_uuid()` |
| `name` | VARCHAR(255) | Firm display name |
| `email` | VARCHAR(255) UNIQUE | Login credential |
| `hashed_password` | TEXT | bcrypt hash |
| `threshold_limit` | FLOAT | Default `1.00` INR |
| `fuzzy_matching_enabled` | BOOLEAN | Default `true` |
| `created_at` | TIMESTAMPTZ | Auto |

### `clients` (data records, not user accounts)
| Column | Type | Notes |
|--------|------|-------|
| `id` | UUID PK | |
| `ca_firm_id` | UUID FK → `ca_firms.id` | Tenant scoping |
| `name` | VARCHAR(255) | Business name |
| `gstin` | VARCHAR(15) | Validated format |
| `is_active` | BOOLEAN | Soft-delete flag; default `true` |
| `created_at` | TIMESTAMPTZ | Auto |

> Clients have no `email`, `password`, or login. The CA creates and manages these records on behalf of the business owners they serve.

---

## API Endpoints (Phase 1)

```
POST   /auth/register            Register a new CA Firm (name, email, password)
POST   /auth/login               Returns access_token + refresh_token
POST   /auth/refresh             Rotate refresh token, issue new access_token
    POST   /auth/logout              Stateless logout (client must discard tokens)

    GET    /firms/me                 Get current firm profile
    PATCH  /firms/me                 Update firm name / email

    POST   /clients                  Create a new client under current firm
    GET    /clients                  List all clients for current firm
    GET    /clients/{client_id}      Get single client detail
    PATCH  /clients/{client_id}      Update client name / GSTIN
    DELETE /clients/{client_id}      Soft-delete (set is_active = false)
    ```

    ---

    ## Security Checklist (Phase 1)

    - [ ] Passwords hashed with bcrypt (cost factor ≥ 12)
    - [ ] Access token TTL: 15 minutes; Refresh token TTL: 7 days
    - [ ] GSTIN format validated with regex `^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]{1}[1-9A-Z]{1}Z[0-9A-Z]{1}$`
    - [ ] All `/clients` routes assert `client.ca_firm_id == current_firm.id` (no IDOR)
    - [ ] Email uniqueness enforced at DB level (UNIQUE constraint)

    ---

    ## Deliverables — Phase 1

    - [ ] `core/database.py` — SQLAlchemy async engine + session factory
    - [ ] `core/config.py` — pydantic-settings (`DATABASE_URL`, `SECRET_KEY`)
    - [ ] `core/security.py` — `hash_password`, `verify_password`, `create_access_token`, `decode_token`
    - [ ] `core/dependencies.py` — `get_current_firm` FastAPI dependency
    - [ ] `app/auth/routes/v1/auth_routes.py` — register, login, refresh, stateless logout
    - [ ] `app/firms/routes/v1/firms_routes.py` — firm profile read/update/delete
    - [ ] `app/clients/routes/v1/clients_routes.py` — full CRUD
    - [ ] `app/clients/clients_models.py` — SQLAlchemy model
    - [ ] `app/auth/auth_models.py` — models
    - [ ] Alembic migration: `0001_create_ca_firms_clients.py`

    ---

    ## Phase 1 Acceptance Criteria

| # | Criterion |
|---|-----------|
| P1-AC1 | CA can register, log in, and receive a valid JWT |
| P1-AC2 | Expired access token returns `401`; refresh endpoint issues new token |
| P1-AC3 | CA can create, list, update, and soft-delete clients |
| P1-AC4 | CA cannot access another firm's clients (returns `403`) |
| P1-AC5 | Invalid GSTIN format is rejected with `422` and a descriptive error |
| P1-AC6 | Duplicate email registration returns `409 Conflict` |

---

---

# Phase 2 — File Upload & Async Parsing

**Goal:** The CA uploads both Excel files for a client — the **Purchase Register (Books)** obtained from the business owner and the **GSTR-2B (Portal)** downloaded from the GST Portal. The system validates each file, stores it, enqueues a parse job, and the CA can track job progress in real time. There is no distinction in who uploads which file — the CA always uploads both.

---

## Modules Built in Phase 2

- `modules/uploads/` — Upload endpoint, `upload_jobs` table, job status API
- `modules/parser/` — Celery `FileParserTask`: read Excel → normalize → bulk insert `invoice_ledger`
- `core/celery.py` — Celery app factory, Redis broker/backend config
- `core/storage.py` — File save/retrieve abstraction (local FS or S3)
- WebSocket `/ws/{job_id}` — Real-time progress push

---

## Database Tables (Phase 2)

### `upload_jobs`
| Column | Type | Notes |
|--------|------|-------|
| `id` | UUID PK | |
| `client_id` | UUID FK → `clients.id` | |
| `ca_firm_id` | UUID FK → `ca_firms.id` | Denormalized for fast auth checks |
| `upload_type` | ENUM `BOOKS\|PORTAL` | |
| `period` | VARCHAR(7) | `YYYY-MM` |
| `file_path` | TEXT | Path in object store |
| `status` | ENUM | `PENDING\|PROCESSING\|COMPLETED\|FAILED` |
| `rows_parsed` | INT | Updated by worker |
| `rows_matched` | INT | Updated after reconciliation |
| `error_message` | TEXT | Null on success |
| `created_at` | TIMESTAMPTZ | |
| `completed_at` | TIMESTAMPTZ | |

### `invoice_ledger` (created in Phase 2, used by Phase 3)
| Column | Type | Notes |
|--------|------|-------|
| `id` | UUID PK | |
| `upload_job_id` | UUID FK | |
| `client_id` | UUID FK | Indexed |
| `source_type` | ENUM `BOOKS\|PORTAL` | |
| `period` | VARCHAR(7) | `YYYY-MM` |
| `raw_invoice_number` | TEXT | Original as-uploaded |
| `normalized_invoice_number` | VARCHAR(100) | Indexed |
| `supplier_gstin` | VARCHAR(15) | Indexed |
| `supplier_name` | TEXT | |
| `taxable_amount` | NUMERIC(15,2) | |
| `igst_amount` | NUMERIC(15,2) | |
| `cgst_amount` | NUMERIC(15,2) | |
| `sgst_amount` | NUMERIC(15,2) | |
| `total_tax_amount` | NUMERIC(15,2) | Computed on insert |
| `status` | ENUM | `UNMATCHED\|PARTIAL_MATCH\|FULLY_MATCHED\|MISMATCHED` |
| `created_at` | TIMESTAMPTZ | |
| `updated_at` | TIMESTAMPTZ | |

**Indexes:**
```sql
CREATE INDEX idx_ledger_client_status        ON invoice_ledger(client_id, status);
CREATE INDEX idx_ledger_match_key            ON invoice_ledger(client_id, normalized_invoice_number, supplier_gstin);
CREATE INDEX idx_ledger_client_source_period ON invoice_ledger(client_id, source_type, period);
```

---

## Normalization Function (Canonical Definition)

```python
import re

def normalize_invoice_number(raw: str) -> str:
    """
    Step 1: Remove all non-alphanumeric characters.
    Step 2: Strip leading zeros.
    """
    step1 = re.sub(r'[^A-Za-z0-9]', '', raw).upper()
    step2 = step1.lstrip('0') or '0'   # guard: all-zero string → "0"
    return step2
```

| Input | After Step 1 | After Step 2 |
|-------|-------------|-------------|
| `ABC/123/01234` | `ABC12301234` | `ABC12301234` |
| `INV-2024-00567` | `INV202400567` | `INV202400567` |
| `01234` | `01234` | `1234` |
| `000` | `000` | `0` |

---

## API Endpoints (Phase 2)

```
POST /reconciliation/upload
  Body (multipart): file, client_id, upload_type, period (optional), is_reupload (optional)
  Response 202: { job_id, status: "PENDING", poll_url }
  Response 400: { error: "MISSING_COLUMNS", detail: [...] }
  Response 409: { error: "DUPLICATE_UPLOAD", detail: "..." }

GET  /jobs/{job_id}/status
  Response 200: { job_id, status, progress_pct, rows_parsed, rows_matched, error, completed_at }

WS   /ws/{job_id}
  Events: progress | completed | failed
```

---

## Celery Task: `FileParserTask`

```
Input:  job_id (UUID), file_path (str)
Steps:
  1. Load file from storage
  2. Read with pandas.read_excel()
  3. Validate mandatory columns present
     (Invoice No., GSTIN, Taxable Amount, IGST, CGST, SGST)
  4. For each row:
       a. normalize_invoice_number(raw)
       b. Validate GSTIN format
       c. Build InvoiceLedger record (status=UNMATCHED)
  5. BULK INSERT all records into invoice_ledger
  6. UPDATE upload_job (status=PROCESSING, rows_parsed=N)
  7. Enqueue MatchingEngineTask(job_id, client_id)
  8. On error: UPDATE upload_job (status=FAILED, error_message=...)
               PUBLISH failed event to Redis channel
```

---

## Deliverables — Phase 2

- [ ] `core/celery.py` — Celery app with Redis broker
- [ ] `core/storage.py` — `save_file(file, path)` / `load_file(path)` abstraction
- [ ] `modules/uploads/router.py` — upload endpoint + job status + WebSocket
- [ ] `modules/uploads/models.py` — `UploadJob` SQLAlchemy model
- [ ] `modules/parser/tasks.py` — `FileParserTask` Celery task
- [ ] `modules/parser/normalizer.py` — `normalize_invoice_number` (canonical, unit-tested)
- [ ] `modules/parser/validator.py` — column validation, GSTIN format check
- [ ] `modules/reconciliation/models.py` — `InvoiceLedger` SQLAlchemy model (used Phase 3)
- [ ] Alembic migrations: `0002_create_upload_jobs.py`, `0003_create_invoice_ledger.py`
- [ ] `tests/phase2/` — normalization edge cases, column validation, duplicate upload rejection

---

## Phase 2 Acceptance Criteria

| # | Criterion |
|---|-----------|
| P2-AC1 | Valid `.xlsx` file returns `202` with a `job_id` within 2 seconds |
| P2-AC2 | File with missing mandatory columns returns `400` with column names listed |
| P2-AC3 | Duplicate upload (same client+period+type) returns `409`; accepted if `is_reupload=true` |
| P2-AC4 | WebSocket receives `progress` events and a final `completed` event |
| P2-AC5 | All rows inserted into `invoice_ledger` with `status=UNMATCHED` |
| P2-AC6 | `normalized_invoice_number` is stored correctly per the normalization spec |
| P2-AC7 | A 10,000-row file is fully parsed and inserted within 60 seconds |

---

---

# Phase 3 — Reconciliation Engine

**Goal:** After parsing, the engine scans ALL unmatched records across ALL periods for a client and resolves matches, partial matches, and mismatches — including cross-period matches.

---

## Modules Built in Phase 3

- `modules/reconciliation/tasks.py` — Celery `MatchingEngineTask`
- `modules/reconciliation/engine.py` — Pure matching logic (testable, no Celery dependency)
- `modules/reconciliation/models.py` — `ReconciliationLog` SQLAlchemy model

---

## Database Tables (Phase 3)

### `reconciliation_log`
| Column | Type | Notes |
|--------|------|-------|
| `id` | UUID PK | |
| `books_invoice_id` | UUID FK → `invoice_ledger.id` | |
| `portal_invoice_id` | UUID FK → `invoice_ledger.id` | |
| `client_id` | UUID FK | |
| `match_type` | ENUM | `FULLY_MATCHED\|PARTIAL_MATCH\|MISMATCHED` |
| `amount_difference` | NUMERIC(15,2) | `abs(books_amt - portal_amt)` |
| `normalization_applied` | TEXT | Description of transform applied |
| `matched_by_job_id` | UUID FK → `upload_jobs.id` | Which upload triggered this match |
| `period_books` | VARCHAR(7) | |
| `period_portal` | VARCHAR(7) | |
| `is_cross_period` | BOOLEAN | `true` if `period_books != period_portal` |
| `matched_at` | TIMESTAMPTZ | |

---

## Matching Algorithm

```
MatchingEngineTask(job_id, client_id):

  1. QUERY all UNMATCHED + PARTIAL_MATCH BOOKS records for client_id
     (across ALL periods — not filtered by current job's period)

  2. For each books_record:
       match_key = (books_record.normalized_invoice_number,
                    books_record.supplier_gstin)

       candidate = QUERY invoice_ledger WHERE
                     client_id = client_id
                     AND source_type = 'PORTAL'
                     AND normalized_invoice_number = match_key[0]
                     AND supplier_gstin = match_key[1]
                     AND status != 'FULLY_MATCHED'
                   ORDER BY period DESC   -- prefer closest period
                   LIMIT 1

       if candidate found:
         diff = abs(books_record.total_tax_amount - candidate.total_tax_amount)
         threshold = ca_firm.threshold_limit

         if diff == 0:
           new_status = 'FULLY_MATCHED'
           match_type = 'FULLY_MATCHED'
         elif diff <= threshold:
           new_status = 'PARTIAL_MATCH'
           match_type = 'PARTIAL_MATCH'
         else:
           new_status = 'MISMATCHED'
           match_type = 'MISMATCHED'

         UPDATE books_record.status = new_status
         UPDATE candidate.status    = new_status
         INSERT reconciliation_log(
           books_invoice_id = books_record.id,
           portal_invoice_id = candidate.id,
           match_type = match_type,
           amount_difference = diff,
           is_cross_period = (books_record.period != candidate.period),
           matched_by_job_id = job_id
         )
       else:
         -- leave status as UNMATCHED; re-evaluated on next upload

  3. UPDATE upload_job(status=COMPLETED, completed_at=now(), rows_matched=N)
  4. PUBLISH completed event to Redis channel job:{job_id}
```

---

## Deliverables — Phase 3

- [ ] `modules/reconciliation/engine.py` — Pure `match_records(books_records, portal_records, threshold)` function
- [ ] `modules/reconciliation/tasks.py` — `MatchingEngineTask` (wraps engine, handles DB I/O)
- [ ] `modules/reconciliation/models.py` — `ReconciliationLog` SQLAlchemy model
- [ ] Alembic migration: `0004_create_reconciliation_log.py`
- [ ] `tests/phase3/` — exact match, partial match, mismatch, cross-period match, no-portal-record edge cases

---

## Phase 3 Acceptance Criteria

| # | Criterion |
|---|-----------|
| P3-AC1 | Identical invoice (same number + GSTIN + exact amount) → both records `FULLY_MATCHED` |
| P3-AC2 | Amount difference ≤ `threshold_limit` → both records `PARTIAL_MATCH` |
| P3-AC3 | Amount difference > `threshold_limit` → both records `MISMATCHED` |
| P3-AC4 | BOOKS record with no matching PORTAL record stays `UNMATCHED` |
| P3-AC5 | Cross-period match sets `reconciliation_log.is_cross_period = true` |
| P3-AC6 | Re-running reconciliation after a new PORTAL upload resolves previously `UNMATCHED` BOOKS records |
| P3-AC7 | `matched_by_job_id` in `reconciliation_log` correctly references the triggering job |

---

---

# Phase 4 — Reports & Dashboard

**Goal:** CA can view summary counts per period, list individual records by status, and download a multi-sheet Excel report.

---

## Modules Built in Phase 4

- `modules/reports/` — Summary API, records listing, Excel report generator

---

## API Endpoints (Phase 4)

```
GET /reconciliation/summary?client_id={uuid}&period={YYYY-MM}
  Response: {
    client_id, period,
    total_books, total_portal,
    fully_matched, partial_match,
    unmatched_books, unmatched_portal,
    cross_period_matches,
    itc_claimable_inr,    -- sum of taxable_amount for FULLY_MATCHED books records
    itc_in_doubt_inr      -- sum of taxable_amount for UNMATCHED + MISMATCHED books records
  }

GET /reconciliation/records?client_id={uuid}&period={YYYY-MM}&status={...}&page={int}&page_size={int}
  Response: { total, page, data: [InvoiceLedgerRecord] }

GET /reconciliation/report/download?client_id={uuid}&period={YYYY-MM}&format=xlsx
  Response: application/vnd.openxmlformats...spreadsheetml.sheet
  Sheets:
    Sheet 1 — Fully Matched
    Sheet 2 — Partial Matches (with amount_difference column)
    Sheet 3 — Unmatched (Books only)
    Sheet 4 — Unmatched (Portal only)
```

---

## Excel Report Structure

| Sheet | Source | Columns |
|-------|--------|---------|
| Fully Matched | `invoice_ledger` (FULLY_MATCHED, BOOKS side) + join to PORTAL | Invoice No (Raw), Normalized, GSTIN, Supplier, Period Books, Period Portal, Taxable Amt, Total Tax |
| Partial Matches | `reconciliation_log` (PARTIAL_MATCH) | + Amount Difference column |
| Unmatched Books | `invoice_ledger` (UNMATCHED, BOOKS) | Invoice No, GSTIN, Supplier, Period, Taxable Amt, Total Tax |
| Unmatched Portal | `invoice_ledger` (UNMATCHED, PORTAL) | Same as above |

---

## Deliverables — Phase 4

- [ ] `modules/reports/router.py` — summary, records listing, download endpoints
- [ ] `modules/reports/service.py` — query logic for summary aggregations
- [ ] `modules/reports/excel_builder.py` — OpenPyXL multi-sheet report generator
- [ ] `tests/phase4/` — summary aggregation correctness, Excel sheet content, pagination

---

## Phase 4 Acceptance Criteria

| # | Criterion |
|---|-----------|
| P4-AC1 | Summary counts are accurate after a full reconciliation run |
| P4-AC2 | `itc_claimable_inr` equals sum of taxable amounts for all `FULLY_MATCHED` BOOKS records for the period |
| P4-AC3 | Records listing supports pagination; `page_size` max enforced (e.g., 100) |
| P4-AC4 | Downloaded `.xlsx` contains exactly 4 sheets with correct data per sheet |
| P4-AC5 | CA can only download reports for their own clients (`403` otherwise) |

---

---

# Phase 5 — Admin & Configuration

**Goal:** Admin can manage CA firms, adjust per-firm matching thresholds, and monitor job health.

---

## Modules Built in Phase 5

- `modules/admin/` — Firm settings management, job monitoring

---

## API Endpoints (Phase 5)

```
PATCH /firms/{firm_id}/settings        (Admin only)
  Body: { threshold_limit: float, fuzzy_matching_enabled: boolean }
  Response 200: { updated: true }

GET   /admin/jobs                      List all jobs with filters (status, date range, firm)
GET   /admin/jobs/{job_id}             Full job detail including error trace
GET   /admin/firms                     List all CA firms
DELETE /admin/firms/{firm_id}          Soft-deactivate a firm

GET   /admin/health                    System health: DB connection, Redis ping, worker count
```

---

## Deliverables — Phase 5

- [ ] Admin role flag on `ca_firms` table (`is_admin BOOLEAN DEFAULT false`)
- [ ] `modules/admin/router.py` — firm management, job monitoring endpoints
- [ ] `modules/admin/dependencies.py` — `require_admin` dependency
- [ ] Alembic migration: `0005_add_admin_flag.py`
- [ ] `tests/phase5/` — admin-only routes reject non-admin users, threshold update propagates to new matches

---

## Phase 5 Acceptance Criteria

| # | Criterion |
|---|-----------|
| P5-AC1 | Non-admin JWT receives `403` on all `/admin/*` routes |
| P5-AC2 | Updating `threshold_limit` affects the next reconciliation run for that firm |
| P5-AC3 | Admin job list shows all jobs across all firms with correct status |
| P5-AC4 | `/admin/health` returns degraded status if Redis or DB is unreachable |

---

---

## Build Order Summary

```
Phase 1  ──►  Phase 2  ──►  Phase 3  ──►  Phase 4  ──►  Phase 5
  Auth          Upload        Engine        Reports       Admin
  Firms         Parser        Log           Export        Config
  Clients       Jobs          Matching
                WS/Poll       Ghost Table
```

Each phase produces a working vertical slice that can be independently tested and demonstrated before the next phase begins.

---

## Tech Stack Reference (All Phases)

| Layer | Technology |
|-------|-----------|
| API Framework | FastAPI + Uvicorn |
| ORM | SQLAlchemy 2.x (async) |
| Migrations | Alembic |
| Task Queue | Celery 5.x |
| Broker / PubSub | Redis 7 |
| Database | PostgreSQL 15 |
| Excel I/O | Pandas + OpenPyXL |
| Auth | python-jose (JWT) + passlib (bcrypt) |
| Config | pydantic-settings |
| Testing | pytest + pytest-asyncio + httpx |
| Containerization | Docker Compose |

---

*Next action: Scaffold Phase 1 — initialize FastAPI project, create `core/` module, implement auth routes and CA Firm / Client models.*
