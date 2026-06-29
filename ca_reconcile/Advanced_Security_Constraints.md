# Advanced Security Constraints (GST Reconciliation)

While standard Mypy typing, Ruff linting, and Bandit static analysis secure the surface structure of the backend, "production-grade" enterprise applications require hardened barriers against business-logic and payload-based abuse. 

This document details the explicitly engineered mitigations addressing the next four core enterprise API vulnerabilities, especially critical as we move into Phase 2 (File Upload processing).

---

## 1. Malicious File Processing (XXE & Code Execution)

**The Enterprise Risk:**
Phase 2 mandates the system upload and process `.xlsx` and `.csv` files representing vast invoice ledgers. Fundamentally, an `.xlsx` file is just a zipped grouping of `.xml` data arrays. A threat actor can craft an Excel file laced with **XML External Entities (XXE)** or malformed macro executions, effectively causing Python's `openpyxl` or `pandas` dataframes to attempt a deep-memory hijack or leak internal server configs back out linearly.

**The Natively Engineered Solution:**
- **Magic-Byte Triggers:** We never trust the simple `.xlsx` string in the upload parameters. We will mathematically lock uploads by scanning the magic bytes of the file array ensuring they map perfectly to pure spreadsheet signatures.
- **Defusing Execution:** The dependency chain parsing these systems will be restricted from traversing local system pathways natively and will specifically employ safe parsers (like `defusedxml` integrations) locking any macro/code injections from spawning in memory.

---

## 2. Resource Exhaustion (Denial of Service via Payload Limits)

**The Enterprise Risk:**
When streaming files asynchronously, standard HTTP engines will aggressively attempt to spool and ingest a payload completely to hand it off. If a user uploads an impossibly large block (e.g., 5GB of junk data), it will bypass the virtual cores entirely, fill up RAM 100%, and trigger an operating system **Out Of Memory (OOM) Crash**, immediately disabling the platform for all other active users.

**The Natively Engineered Solution:**
- **Streaming Hard-Caps:** We will enforce an aggressive and strict `Content-Length` intercept logic or stream-size validation middleware inside the FastAPI network envelope. 
- If the boundary determines a payload crosses (e.g.) `15 Megabytes`, the upload buffer securely drops the pipe immediately (`HTTP 413 Payload Too Large`) long before Python ever evaluates the chunking inside memory.

---

## 3. Mass Assignment (Over-Posting Vulnerabilities)

**The Enterprise Risk:**
When performing updates on active resources (e.g. `PATCH /api/v1/clients`), some backend implementations will blindly take the raw JSON dictionary passed from the frontend and iterate over it directly transferring fields to the active SQL entity. If an attacker injects `{"name": "test", "is_active": false, "ca_firm_id": "other-uuid"}`, the server would brutally overwrite critical boundaries if blindly iterating the payload.

**The Natively Engineered Solution:**
- **Pydantic Hard-Clamping:** Mass assignment is mathematically defeated by our `_schemas.py` files. Pydantic models (like `ClientUpdate`) solely contain explicit fields allowed for editing (`email`, `gstin`, `mobile`).
- When FastAPI unpacks the external `PATCH` payload, any injected fields outside of this hard schema (such as internal permissions flags or ID relationships) are systematically stripped and physically dropped from the dictionary format natively.

---

## 4. Brute Force Credential Targeting (Broken Auth)

**The Enterprise Risk:**
Because caching dependencies (Redis) were deferred to streamline the Phase 1 backend, the `/auth/login` endpoint has no "memory" to determine if one specific host has hit the endpoint repeatedly. Without a boundary, a botnet can blast tens of thousands of requests sequentially trying infinite dictionary attacks against target `.email` strings until they guess a successful CA password.

**The Natively Engineered Solution:**
- For true enterprise networking, the final boundary deployed will be **Rate Limiting**. Utilizing an API load balancer (Nginx / Cloudflare) or a tight internal throttling library (like `slowapi`), simple algorithmic limits apply constraints directly: e.g. Maximum `5` POST requests to `/login` natively tracked to an originating IP limit before forcing a rolling 10-minute ban mechanism.
