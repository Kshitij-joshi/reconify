# GST Reconciliation Web Application
## Business Requirement Document (BRD) & High-Level Design (HLD)
**Version:** 1.0  
**Date:** March 29, 2026  
**Status:** Draft

---

# Part 1 — Business Requirement Document (BRD)

---

## 1. Executive Summary

Chartered Accountants (CAs) in India are legally required to reconcile their clients' purchase records (maintained in internal spreadsheets called "Purchase Registers") with government-portal data ("GSTR-2B") to claim Input Tax Credit (ITC) accurately. The current process is entirely manual: CAs download GSTR-2B from the GST Portal, open it alongside the Purchase Register in Excel, and manually attempt to match Supplier GSTINs, Invoice Numbers, and Tax Amounts — a process that is time-consuming, error-prone, and non-scalable when data spans multiple tax periods.

This application automates that reconciliation workflow. Its core differentiator is a **persistent ledger architecture** (the "Ghost Table" strategy) that ensures no uploaded record is ever discarded. Each unmatched invoice from any prior period is re-evaluated every time new data arrives, solving the real-world problem of suppliers filing their returns weeks or months after the corresponding purchase was made.

---

## 2. Business Objectives

| # | Objective | Success Metric |
|---|-----------|----------------|
| B1 | Reduce manual reconciliation time per client | From ~4 hours to <15 minutes per reconciliation cycle |
| B2 | Eliminate missed ITC due to cross-period filing gaps | 0 unchecked UNMATCHED records older than 90 days |
| B3 | Provide audit-ready reconciliation logs | Every match/mismatch traceable to source record IDs |
| B4 | Support non-periodic uploads | System correctly handles gaps of 1, 2, or 3+ months |

---

## 3. User Personas

The system has **two user personas only**. Business owners (clients of the CA) are **not** system users — they interact with the CA offline and receive the final reconciliation report outside the system.

### Persona 1 — The Chartered Accountant (CA)

| Attribute | Detail |
|-----------|--------|
| **Role** | Sole end-user of the application; manages 20–200 client accounts |
| **Goal** | Produce a reconciliation report quickly and confidently for each client per GST filing period |
| **Pain Point** | Invoice numbers on the purchase register rarely match the portal format exactly (e.g., `ABC/123/01234` vs `01234`). Suppliers often file late, creating cross-month mismatches |
| **Technical Comfort** | Moderate — comfortable with Excel, web portals; not a developer |
| **Key Need** | Upload both the client's Purchase Register (Books) **and** the GSTR-2B (Portal) for each client; receive a clear MATCHED / UNMATCHED / PARTIAL status per invoice; download the exportable report |
| **Upload Responsibility** | The CA obtains the client's Purchase Register directly from the business owner (offline) and downloads GSTR-2B from the GST Portal, then uploads **both** files to this system |

> **Note — The Business Owner (Client):** The CA's client is a **data entity in the system** (a `client` record with a GSTIN), not a system user. They hand their Purchase Register to the CA outside this platform and receive only the final reconciliation report (a PDF/Excel) from the CA. They have no login and no direct interaction with this application.

### Persona 2 — System Administrator

| Attribute | Detail |
|-----------|--------|
| **Role** | Manages CA firm accounts, configures threshold limits |
| **Goal** | Keep the platform healthy, manage storage, onboard new CA firms |
| **Key Need** | User management, job monitoring dashboard, configurable matching thresholds |

---

## 4. Functional Requirements

### FR-1: File Upload & Management

- **FR-1.1** The system SHALL accept Excel files (`.xlsx`, `.xls`) for both Purchase Register (Books) and GSTR-2B (Portal) uploads. Both file types are uploaded by the CA on behalf of their client.
- **FR-1.2** Each upload SHALL be tagged with: `client_id` (the CA's client record), `upload_type` (`BOOKS` for the client's Purchase Register, or `PORTAL` for the GSTR-2B downloaded from the GST Portal), and `period` (month/year, optionally inferred from file contents). Both uploads are performed by the authenticated CA.
- **FR-1.3** The system SHALL validate column headers on upload and return structured errors if mandatory columns are missing (e.g., Invoice No., GSTIN, Taxable Amount, Tax Amount).
- **FR-1.4** The system SHALL return HTTP `202 Accepted` with a `job_id` immediately on upload; file processing SHALL occur asynchronously.
- **FR-1.5** Duplicate file uploads (same `client_id` + `period` + `upload_type` combination) SHALL be flagged and rejected unless the user explicitly marks it as a re-upload/correction.

### FR-2: The Ghost Table Ledger

- **FR-2.1** ALL records parsed from uploaded files SHALL be persisted to the `invoice_ledger` table with an initial status of `UNMATCHED`.
- **FR-2.2** Records SHALL NEVER be deleted from the ledger; only their status field SHALL change.
- **FR-2.3** On every new file upload, the reconciliation engine SHALL scan ALL `UNMATCHED` and `PARTIAL_MATCH` records in the ledger (not just the current period) to attempt cross-period matching.
- **FR-2.4** Valid ledger statuses: `UNMATCHED`, `PARTIAL_MATCH` (amount mismatch within threshold), `FULLY_MATCHED`, `MISMATCHED` (conflicting data outside threshold).

### FR-3: Fuzzy & Normalized Matching Engine

- **FR-3.1** Before any comparison, the system SHALL normalize invoice numbers using the following rule: strip all non-alphanumeric characters, then strip leading zeros.
  - Example: `ABC/123/01234` → `ABC12301234`; `01234` → `1234`
- **FR-3.2** Primary match key: normalized `invoice_number` + `supplier_gstin`.
- **FR-3.3** Amount matching SHALL use a configurable `threshold_limit` (default: ±1.00 INR). If amounts differ within threshold → `PARTIAL_MATCH`; exact match → `FULLY_MATCHED`; outside threshold → `MISMATCHED`.
- **FR-3.4** The system SHALL log the normalization transformation applied to each invoice number for auditability.

### FR-4: Reconciliation Results & Reporting

- **FR-4.1** A reconciliation summary SHALL be available per `client_id` + `period`, showing counts per status.
- **FR-4.2** The system SHALL generate a downloadable Excel report with:
  - Sheet 1: Fully Matched records
  - Sheet 2: Partial Matches (with amount difference)
  - Sheet 3: Unmatched — In Books only
  - Sheet 4: Unmatched — In Portal only
- **FR-4.3** Every match SHALL be logged in `reconciliation_log` with references to both source record IDs.

### FR-5: Configuration

- **FR-5.1** `threshold_limit` SHALL be configurable per CA firm (not globally fixed).
- **FR-5.2** Admins SHALL be able to set matching rules (e.g., enable/disable fuzzy matching for a specific client).

### FR-6: Authentication & Multi-tenancy

- **FR-6.1** The system SHALL support JWT-based authentication. **Only CA firms have login credentials**; business owner clients do not have system accounts.
- **FR-6.2** Each CA firm is an isolated tenant; a CA SHALL NOT access another firm's data.
- **FR-6.3** A CA may register multiple clients (business entities / GSTINs) under their firm. These client records are data entities, not user accounts. The CA uploads both the Books and Portal Excel files for each client.

---

## 5. Non-Functional Requirements

| Category | Requirement |
|----------|-------------|
| Performance | File with 10,000 rows SHALL complete processing in <60 seconds |
| Scalability | Celery worker pool SHALL scale horizontally; Redis as broker |
| Availability | 99.5% uptime for the API layer |
| Security | PII (GSTIN, business names) stored encrypted at rest; HTTPS enforced |
| Auditability | All status changes logged with timestamps and job_id references |
| Data Retention | Ledger records retained for minimum 7 years (GST statute of limitations) |

---

## 6. Out of Scope (v1.0)

- GSTR-2A reconciliation (only GSTR-2B in scope)
- Direct GST Portal API integration (file upload only, no OAuth with GSTN)
- Mobile native app
- Automated CA-to-client notifications (email/SMS)
- Role-based access within a CA firm (e.g., junior CA vs. partner)

---
---

# Part 2 — High-Level Design (HLD)

---

## 1. System Architecture

```mermaid
graph TB
    subgraph Client["Client Layer"]
        Browser["Web Browser\n(React / Vue SPA)"]
    end

    subgraph API["API Layer — FastAPI"]
        GW["API Gateway / Router"]
        AuthMW["JWT Auth Middleware"]
        UploadEP["POST /reconciliation/upload"]
        StatusEP["GET /jobs/{job_id}/status"]
        ReportEP["GET /reconciliation/report"]
        WS["WebSocket /ws/{job_id}"]
    end

    subgraph Queue["Async Processing Layer"]
        Redis["Redis\n(Celery Broker + Result Backend)"]
        Worker1["Celery Worker 1\n(File Parser Task)"]
        Worker2["Celery Worker 2\n(Matching Engine Task)"]
    end

    subgraph Storage["Persistence Layer"]
        PG[("PostgreSQL\nGhost Table Ledger")]
        FileStore["Object Storage\n(S3 / Local FS)\nRaw Excel Files"]
    end

    Browser -->|HTTPS REST + WebSocket| GW
    GW --> AuthMW
    AuthMW --> UploadEP
    AuthMW --> StatusEP
    AuthMW --> ReportEP
    AuthMW --> WS

    UploadEP -->|Store raw file| FileStore
    UploadEP -->|Enqueue parse_and_reconcile task| Redis
    UploadEP -->|Return 202 + job_id| Browser

    Redis --> Worker1
    Worker1 -->|Parse Excel, persist rows| PG
    Worker1 -->|Enqueue reconcile task| Redis
    Redis --> Worker2
    Worker2 -->|Query + update ledger| PG
    Worker2 -->|Publish status update| Redis

    StatusEP -->|Poll job result| Redis
    WS -->|Subscribe to job channel| Redis

    style PG fill:#336791,color:#fff
    style Redis fill:#D82C20,color:#fff
```

---

## 2. Component Descriptions

| Component | Technology | Responsibility |
|-----------|------------|----------------|
| API Gateway | FastAPI + Uvicorn | Route requests, enforce auth, return 202 on upload |
| File Parser Task | Celery + Pandas/OpenPyXL | Parse Excel, validate columns, normalize invoice numbers, persist to `invoice_ledger` |
| Matching Engine Task | Celery + SQLAlchemy | Query all UNMATCHED records, apply normalization + threshold logic, update statuses, write `reconciliation_log` |
| Ghost Table Ledger | PostgreSQL | Persistent invoice store — never truncated |
| Result Backend | Redis | Store Celery task states; WebSocket pub/sub for real-time status |
| Report Generator | Pandas + OpenPyXL | Build multi-sheet Excel report on demand |

---

## 3. Database Schema (ERD)

```mermaid
erDiagram
    CA_FIRM {
        uuid id PK
        string name
        string email
        string hashed_password
        float threshold_limit
        bool fuzzy_matching_enabled
        timestamp created_at
    }

    CLIENT {
        uuid id PK
        uuid ca_firm_id FK
        string name
        string gstin
        timestamp created_at
    }

    UPLOAD_JOB {
        uuid id PK
        uuid client_id FK
        uuid ca_firm_id FK
        string upload_type "BOOKS | PORTAL"
        string period "YYYY-MM"
        string file_path
        string status "PENDING|PROCESSING|COMPLETED|FAILED"
        string error_message
        timestamp created_at
        timestamp completed_at
    }

    INVOICE_LEDGER {
        uuid id PK
        uuid upload_job_id FK
        uuid client_id FK
        string source_type "BOOKS | PORTAL"
        string period "YYYY-MM"
        string raw_invoice_number
        string normalized_invoice_number
        string supplier_gstin
        string supplier_name
        float taxable_amount
        float igst_amount
        float cgst_amount
        float sgst_amount
        float total_tax_amount
        string status "UNMATCHED|PARTIAL_MATCH|FULLY_MATCHED|MISMATCHED"
        timestamp created_at
        timestamp updated_at
    }

    RECONCILIATION_LOG {
        uuid id PK
        uuid books_invoice_id FK
        uuid portal_invoice_id FK
        uuid client_id FK
        string match_type "FULLY_MATCHED|PARTIAL_MATCH|MISMATCHED"
        float amount_difference
        string normalization_applied
        uuid matched_by_job_id FK
        string period_books
        string period_portal
        bool is_cross_period
        timestamp matched_at
    }

    CA_FIRM ||--o{ CLIENT : "manages"
    CLIENT ||--o{ UPLOAD_JOB : "has"
    UPLOAD_JOB ||--o{ INVOICE_LEDGER : "produces"
    INVOICE_LEDGER ||--o| RECONCILIATION_LOG : "books_side"
    INVOICE_LEDGER ||--o| RECONCILIATION_LOG : "portal_side"
    CLIENT ||--o{ RECONCILIATION_LOG : "belongs_to"
```

### Key Index Strategy

| Index | Purpose |
|-------|---------|
| `invoice_ledger(client_id, status)` | Efficient UNMATCHED record scans |
| `invoice_ledger(client_id, normalized_invoice_number, supplier_gstin)` | Match key lookups |
| `invoice_ledger(client_id, source_type, period)` | Period-based reporting |
| `reconciliation_log(client_id, matched_by_job_id)` | Job-level result retrieval |

---

## 4. API Definitions (OpenAPI Standard)

### 4.1 Authentication

```
POST /auth/login
  Request:  { email: string, password: string }
  Response 200: { access_token: string, token_type: "bearer", expires_in: int }

POST /auth/refresh
  Headers: Authorization: Bearer <refresh_token>
  Response 200: { access_token: string }
```

### 4.2 Upload & Job Management

```
POST /reconciliation/upload
  Headers: Authorization: Bearer <token>
  Content-Type: multipart/form-data
  Body:
    file:        binary   (required) Excel file
    client_id:   uuid     (required)
    upload_type: enum     (required) BOOKS | PORTAL
    period:      string   (optional) "YYYY-MM" — inferred from file if omitted
    is_reupload: boolean  (optional, default false)

  Response 202 Accepted:
    {
      job_id:   uuid,
      status:   "PENDING",
      message:  "File received. Processing started.",
      poll_url: "/jobs/{job_id}/status"
    }

  Response 400: { error: "MISSING_COLUMNS", detail: ["Invoice No.", "GSTIN"] }
  Response 409: { error: "DUPLICATE_UPLOAD", detail: "..." }

---

GET /jobs/{job_id}/status
  Headers: Authorization: Bearer <token>
  Response 200:
    {
      job_id:        uuid,
      status:        "PENDING|PROCESSING|COMPLETED|FAILED",
      progress_pct:  int (0–100),
      rows_parsed:   int,
      rows_matched:  int,
      error:         string | null,
      completed_at:  datetime | null
    }
```

### 4.3 Reconciliation Reports

```
GET /reconciliation/summary?client_id={uuid}&period={YYYY-MM}
  Headers: Authorization: Bearer <token>
  Response 200:
    {
      client_id:             uuid,
      period:                "YYYY-MM",
      total_books:           int,
      total_portal:          int,
      fully_matched:         int,
      partial_match:         int,
      unmatched_books:       int,
      unmatched_portal:      int,
      cross_period_matches:  int,
      itc_claimable_inr:     float,
      itc_in_doubt_inr:      float
    }

---

GET /reconciliation/records
  Query: client_id={uuid}&period={YYYY-MM}&status={UNMATCHED|PARTIAL_MATCH|FULLY_MATCHED|MISMATCHED}&page={int}&page_size={int}
  Headers: Authorization: Bearer <token>
  Response 200:
    {
      total: int,
      page:  int,
      data:  [ InvoiceLedgerRecord ]
    }

---

GET /reconciliation/report/download?client_id={uuid}&period={YYYY-MM}&format=xlsx
  Headers: Authorization: Bearer <token>
  Response 200: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet
  Content: Multi-sheet Excel
    Sheet 1: Fully Matched
    Sheet 2: Partial Matches (with amount difference column)
    Sheet 3: Unmatched — In Books only
    Sheet 4: Unmatched — In Portal only
```

### 4.4 Configuration

```
PATCH /firms/{firm_id}/settings
  Headers: Authorization: Bearer <token>  (Admin only)
  Body:     { threshold_limit: float, fuzzy_matching_enabled: boolean }
  Response 200: { updated: true }
```

### 4.5 WebSocket

```
WS /ws/{job_id}
  Headers: Authorization: Bearer <token>
  Server pushes JSON events:
    { event: "progress",  pct: int, rows_parsed: int }
    { event: "completed", summary: { fully_matched: int, unmatched: int, ... } }
    { event: "failed",    error: string }
```

---

## 5. Reconciliation Logic — Sequence Diagram

```mermaid
sequenceDiagram
    actor CA as CA (User)
    participant FE as Frontend
    participant API as FastAPI
    participant Redis as Redis (Broker)
    participant Parser as Celery: FileParserTask
    participant Engine as Celery: MatchingEngineTask
    participant DB as PostgreSQL (Ghost Ledger)

    CA->>FE: Uploads Excel file (Books or Portal)
    FE->>API: POST /reconciliation/upload (multipart)
    API->>API: Validate headers and columns
    API->>DB: INSERT upload_job (status=PENDING)
    API->>Redis: Enqueue parse_and_store(job_id, file_path)
    API-->>FE: 202 Accepted { job_id }
    FE->>FE: Begin polling GET /jobs/{job_id}/status or open WS

    Note over Redis,Parser: Worker picks up parse task
    Parser->>Parser: Read Excel via Pandas/OpenPyXL
    Parser->>Parser: Validate rows and normalize each invoice_number
    Note right of Parser: normalize = strip non-alnum then strip leading zeros
    Parser->>DB: BULK INSERT into invoice_ledger (status=UNMATCHED)
    Parser->>DB: UPDATE upload_job (status=PROCESSING)
    Parser->>Redis: Enqueue run_reconciliation(job_id, client_id)

    Note over Redis,Engine: Matching Engine picks up reconciliation task
    Engine->>DB: QUERY all UNMATCHED and PARTIAL_MATCH records for client
    Note right of Engine: Scans ALL periods, not just the current upload period

    loop For each UNMATCHED BOOKS record
        Engine->>Engine: Build match key (normalized_invoice_no + supplier_gstin)
        Engine->>DB: QUERY PORTAL records with same key and status != FULLY_MATCHED
        alt Portal record found
            Engine->>Engine: Compare amounts against threshold_limit
            alt abs(books_amt - portal_amt) <= threshold_limit
                Engine->>DB: UPDATE both records to FULLY_MATCHED or PARTIAL_MATCH
                Engine->>DB: INSERT reconciliation_log (books_id, portal_id, is_cross_period, amount_diff)
                Note right of Engine: is_cross_period = true if period_books != period_portal
            else Amount difference exceeds threshold_limit
                Engine->>DB: UPDATE both records to MISMATCHED
                Engine->>DB: INSERT reconciliation_log (match_type=MISMATCHED)
            end
        else No Portal record found
            Engine->>Engine: Record stays UNMATCHED and will be re-evaluated on next upload
        end
    end

    Engine->>DB: UPDATE upload_job (status=COMPLETED, completed_at=now())
    Engine->>Redis: PUBLISH completed event with reconciliation summary
    Redis-->>FE: WebSocket push OR next poll returns COMPLETED
    FE-->>CA: Show reconciliation summary and download report link
```

---

## 6. Normalization Function Specification

The normalization is a **two-step pure function** applied identically in both the Parser task (on ingest) and any ad-hoc query logic:

```
normalize(raw: str) -> str

  Step 1 — Remove all characters that are NOT alphanumeric (A–Z, 0–9):
    "ABC/123/01234"  →  "ABC12301234"
    "INV-2024-00567" →  "INV202400567"

  Step 2 — Strip leading zeros from the resulting string:
    "ABC12301234"    →  "ABC12301234"  (no change; leading char is alpha)
    "0001234"        →  "1234"
    "01234"          →  "1234"

Storage:  invoice_ledger.normalized_invoice_number (persisted, indexed)
Match key: normalized_invoice_number + supplier_gstin (composite)
```

> The normalized value is stored persistently so the matching engine queries directly on the indexed column without re-normalizing at query time.

---

## 7. Technology & Deployment Stack

```mermaid
graph LR
    subgraph Runtime
        FE["Frontend SPA\n(React / Vue)"]
        API["FastAPI\n(Uvicorn + Gunicorn)"]
        CW["Celery Workers\n(2+ instances)"]
    end

    subgraph Data
        PG[("PostgreSQL 15\n+ pgcrypto for UUID")]
        Redis[("Redis 7\nBroker + PubSub")]
        FS["File Storage\n(S3 or local volume)"]
    end

    subgraph Infra
        Nginx["Nginx\nReverse Proxy + TLS"]
        Docker["Docker Compose /\nKubernetes"]
    end

    Nginx --> FE
    Nginx --> API
    API --> PG
    API --> Redis
    API --> FS
    CW --> PG
    CW --> Redis
    CW --> FS
    Docker -.->|Orchestrates| Runtime
    Docker -.->|Orchestrates| Data
```

---

## 8. Key Design Decisions & Trade-offs

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Async processing pattern | 202 + job_id + poll/WebSocket | Excel parsing is CPU-bound; blocking request threads degrades API responsiveness |
| Never-delete ledger | Ghost Table strategy | Cross-period matching requires all-time history; deletion breaks auditability |
| Normalization on ingest | Store `normalized_invoice_number` at write time | Avoids re-normalizing on every match query; enables DB index use |
| Match key = normalized_inv + supplier_gstin | Composite key | GSTIN alone is insufficient; invoice number alone is ambiguous across suppliers |
| `PARTIAL_MATCH` status | Separate from `FULLY_MATCHED` | Allows CA to decide whether to accept rounding differences; retains full audit trail |
| `is_cross_period` flag | Boolean on `reconciliation_log` | Lets CA immediately identify ITC claims relating to late-filing suppliers |
| Threshold per CA firm | Configurable at firm level | Different clients may have different tolerance; CBIC permits minor rounding |

---

## 9. Security Considerations

| Concern | Mitigation |
|---------|-----------|
| Multi-tenant data isolation | All queries scoped by `ca_firm_id`; enforced at ORM layer |
| Authentication | JWT with short expiry (15 min) + refresh token rotation |
| File upload abuse | Validate MIME type + file size limit; store in isolated paths per tenant |
| GSTIN / PII exposure | Encrypt sensitive columns at rest using pgcrypto; HTTPS in transit |
| SQL Injection | SQLAlchemy ORM parameterized queries; no raw SQL string interpolation |
| Job status access | `job_id` ownership verified before returning status (no IDOR) |

---

*Document prepared by: Senior Software Architect & Technical Lead*  
*Next step: Scaffold FastAPI project, implement SQLAlchemy models, and build Celery task chain (FileParserTask → MatchingEngineTask).*
