---
description: Strict architectural guidelines for generating new models, schemas, services, and routes in a FastApi modular monolith using SQLAlchemy 2.0.
---

# Production-Grade FastAPI Module Best Practices

When generating code for this application (e.g., creating a new module), adhere strictly to the following architectural, performance, and security constraints. 

## 1. Directory Structure (Domain-Driven Design)
Create all models, schemas, generic utilities, and exception overrides within a dedicated slice named after the domain entity. 
Example structure for a `clients` module:
- `app/clients/clients_models.py` (SQLAlchemy representations)
- `app/clients/clients_schemas.py` (Pydantic V2 definitions)
- `app/clients/clients_service.py` (Business Logic)
- `app/clients/clients_exceptions.py` (Domain Rules)
- `app/clients/routes/v1/clients_routes.py` (HTTP Transport Layer)

## 2. Models (`_models.py`)
- **Native UUID Generation**: Primary keys (`id`) must be assigned via `default=uuid.uuid4` directly traversing Python before executing `INSERT`, accompanied by `server_default=text("gen_random_uuid()")`.
- **Eager Default Mapping**: Include `__mapper_args__ = {"eager_defaults": True}`.
- **Timestamps**: Ensure `created_at` and `updated_at` timestamps utilize `default=lambda: datetime.now(timezone.utc)` locally, preventing redundant SQL `RETURNING / async db.refresh()` loops entirely. 
- Ensure all foreign keys and compound indexes are well commented and explicitly defined using `__table_args__`.

## 3. Schemas (`_schemas.py`)
- Use **Pydantic V2** entirely (`BaseModel`, `ConfigDict`).
- Apply rigorous `Field(...)` length clamps. E.g., emails require `EmailStr`; massive DDOS string-allocations MUST be mitigated by strict `max_length`.
- Enforce schema matching via regex constraints for custom identifiers (e.g. `pattern=...` strings).

## 4. Business Service Logic (`_service.py`)
- **Do not leak HTTP constraints** (like headers or HTTPExceptions) into the Service layer. The service strictly handles the application Domain.
- **Enforce IDOR Data Boundaries**: Every single database query fetching, updating, or deleting a resource MUST explicitly append `.where(Entity.ca_firm_id == ca_firm_id)` where the `ca_firm_id` guarantees it natively originates from the cryptographically verified JWT token. There are zero exceptions to this rule; endpoints never blindly trust the payload IDs.
- Handle Transactions with **SQLAlchemy 2.0 Async Context Managers**:
  ```python
  async with db.begin():
      db.add(entity)
      await db.flush()
  ```
  *Note:* Because defaults are handled in Python (`models.py`), do NOT use `await db.refresh()` to fetch primary keys on insertion.

## 5. Domain Exception Mapping (`_exceptions.py` & `utils.py`)
- Never crash the `db.begin()` flush with native SQL constraints inside the HTTP layer. Wrap service executions and utilize `IntegrityError` interception gracefully. 
- Map any SQL string constraint collisions (e.g. duplicate PAN numbers, usernames) seamlessly back into detailed Python Exception subclasses leveraging OOP inheritance (e.g. inheritance from `DuplicateFieldError`).

## 6. HTTP Routers (`_routes.py`)
- Standardize all endpoints beneath `/api/v1/[module-name]`.
- Routers MUST be extremely thin. 90% of business logic belongs in the `_service.py`.
- **Global HTTP Exception Formatters**: Use standard `try/except` mapping domain exceptions straight out to strictly documented responses (`status_code=status.HTTP_409_CONFLICT`).
- **NO `Exception` Swallowing**: Do NOT wrap generic `Exception` types inside the routers. Allow fatal crashes to bubble upwards seamlessly to the Global `@app.exception_handler(Exception)` gateway interceptor in `main.py` so that their complete stack traces are natively preserved across file boundaries.

## 7. Logging Standard
Always import and leverage `from loguru import logger`.
- `.debug()`: Tracing functional entrance into business logic. 
- `.info()`: Successful transaction closures and generated PK IDs.
- `.warning()`: When a domain rule crashes, an invalid JWT is supplied, or an active account is compromised.
- `.exception()`: Placed strictly within the Global Gateway Exception Handler in `main.py` to catch raw system crashes and dump their full file-by-file traceability safely into the server logs without leaking the footprint to the UI.

## 8. SAST & Static Analysis Compliance
All new code must pass `ruff`, `mypy`, and `bandit` seamlessly. Adhere to these exact strict syntax requirements across all files:
- **Mypy Strict Typing**: ALL function definitions (including asynchronous FastAPI `.get()`, `.post()` routes) MUST have explicit return types assigned natively. Example: `async def get_client(...) -> Any:`.
- **Ruff Exception Wrapping (`B904`)**: When suppressing an internal error or re-raising an HTTP equivalent inside an `except` block, YOU MUST use the `from` wrapper natively (e.g. `raise HTTPException() from exc`) strictly preventing erased Postgres stack-traces.
- **Ruff Module Parsing (`E402` & `F401`)**: Absolutely NO module-level docstrings (`""" String """`) can be situated between `import` statements. The docstring MUST be placed exactly at line 1. Cleanly discard any orphaned or unused imports explicitly. 
- **Bandit Security Standards**: Completely avoid raw string SQL executions or hardcoded JWT/DB constants. Depend entirely on `Settings` mappings, and utilize `passlib` for authentic encryptions naturally intercepting `B101` and `B105` security risks.

## 9. Advanced API Security (Phase 2 Uploads)
- **XXE & Safe File Parsing**: Never trust `pd.read_excel()` blindly. Excel/XML parsers must strictly reject external entity processing. Validate MIME types mathematically via magic-byte signatures (not raw string `.xlsx` extension scraping).
- **Resource Exhaustion (OOM DOs)**: You MUST install an impenetrable payload size-limit barrier acting strictly before memory allocation. FastAPI `UploadFile` streams must be cut precisely at the configured MB ceiling (e.g., throwing HTTP 413 out immediately).
- **Mass Assignment Enforcement**: Pydantic models must be completely exact regarding what fields a `PATCH` payload is natively allowed to modify. Exclude internally bounded dependencies entirely like `is_active` or `ca_firm_id`.
- **Brute Force Protection**: (Whenever the architecture warrants real-world networking), login and high computation pathways will strictly inject `slowapi` boundaries.