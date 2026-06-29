# Reconciliation Settings — Design Document

**Scope:** `clients` table  
**Fields:** `threshold_limit`, `fuzzy_matching_enabled`  
**Decision Date:** April 2026

---

## Why Client-Level, Not Firm-Level

These settings live on the `Client` record — not on `CaFirm` — because the **risk profile and invoicing behavior of each client varies independently** of who their CA is.

A single CA firm may simultaneously manage:
- A small kirana store (loose invoice formatting, high tolerance is fine)
- A pharma distributor under GST audit (strict matching only, zero tolerance for fuzzy positives)
- A government contractor (rigid invoice formats, no fuzzy needed)
- A construction firm with dozens of subcontractors (inconsistent formats, fuzzy helps)

A firm-wide switch would force a compromise that works poorly for all of them.

---

## `threshold_limit`

### What It Is

The **maximum INR difference** permitted between a Books invoice amount and its Portal counterpart for the match to be classified as `PARTIAL_MATCH` rather than `MISMATCHED`.

### Why It Exists

The GST portal sometimes reflects minor rounding differences vs the CA's books — a difference of a few paise that is **not a genuine discrepancy**, just an arithmetic artifact from how different systems round intermediate calculations.

Without a threshold, every such invoice would surface as `MISMATCHED`, burying the CA in false-positive alerts.

### Matching Logic

```
diff = abs(books.total_tax_amount - portal.total_tax_amount)

if diff == 0:
    status = FULLY_MATCHED

elif diff <= client.threshold_limit:
    status = PARTIAL_MATCH      # close enough; no CA action needed

else:
    status = MISMATCHED         # genuine discrepancy; CA must investigate
```

### Values & Guidance

| Value | Effect | Recommended For |
|---|---|---|
| `0.00` | Only exact amounts match; any difference → MISMATCHED | High-value / audited clients |
| `1.00` *(default)* | Up to ₹1 difference tolerated as PARTIAL_MATCH | Most clients |
| `5.00` | Up to ₹5 tolerated | Small businesses with rounding-heavy invoices |
| `> 10.00` | Use with caution — genuine errors may be silently classified as PARTIAL_MATCH | Not recommended |

### DB Column

```sql
threshold_limit  FLOAT  NOT NULL  DEFAULT 1.00
```

---

## `fuzzy_matching_enabled`

### What It Is

A toggle that controls whether the reconciliation engine runs a **second fuzzy-match pass** on invoice numbers that failed exact normalized matching.

### Two-Pass Matching Strategy

```
Pass 1 — Exact Normalized Match (always runs)
  normalize(invoice_number) == normalize(portal_invoice_number)
  AND supplier_gstin == supplier_gstin

  If match found → classify by threshold_limit → done.

Pass 2 — Fuzzy Match (only if fuzzy_matching_enabled = true)
  For each remaining UNMATCHED Books record:
    Run string similarity (e.g. token-sort ratio) against PORTAL candidates
    with same supplier_gstin.
    If similarity >= fuzzy_threshold (e.g. 85%) → candidate match found
    → classify by threshold_limit.
```

### Why It Exists

In practice, the same real-world invoice can appear with different formatting between the two sources:

| Books | Portal | Normalized Books | Normalized Portal | Exact Match? | Fuzzy Match? |
|---|---|---|---|---|---|
| `INV/2024/00123` | `INV-2024-123` | `INV202400123` | `INV2024123` | ❌ | ✅ |
| `GST/JAN/001` | `GSTJAN001` | `GSTJAN001` | `GSTJAN001` | ✅ | ✅ |
| `ABC/001` | `XYZ/001` | `ABC001` | `XYZ001` | ❌ | ❌ (diff supplier) |

### Risk of Enabling

Fuzzy matching can produce **false positives** — two genuinely different invoices that look similar get incorrectly linked. This is why it is opt-out, not opt-in, on a per-client basis.

### When to Disable

| Client Situation | Recommendation |
|---|---|
| Under GST audit | ❌ Disable — auditors require exact provable matches |
| High-value B2B (pharma, govt contracts) | ❌ Disable — cost of a false positive is high |
| Standardized ERP-generated invoices | ❌ Disable — invoices are already consistent |
| Small/medium businesses, manual invoicing | ✅ Enable (default) |
| Many subcontractor invoices | ✅ Enable |

### DB Column

```sql
fuzzy_matching_enabled  BOOLEAN  NOT NULL  DEFAULT true
```

---

## API Exposure

### On Client Create (`POST /clients`)

Both fields are optional and default to safe values:

```json
{
  "name": "Sharma Traders",
  "email": "sharma@example.com",
  "gstin": "27AABCS1429B1Z1",
  "threshold_limit": 1.00,
  "fuzzy_matching_enabled": true
}
```

### On Client Update (`PATCH /clients/{id}`)

Both fields can be updated independently at any time:

```json
{
  "threshold_limit": 0.00,
  "fuzzy_matching_enabled": false
}
```

> Changing these settings takes effect on the **next reconciliation run**. Existing `reconciliation_log` records are not retroactively updated.

### On Client Response (`GET /clients`, `GET /clients/{id}`)

Both fields are always returned so the CA can see the current settings.

---

## Future: Firm-Level Defaults (Phase 5)

If needed in Phase 5, `CaFirm` can get:
- `default_threshold_limit` — used as the initial value when creating a new client
- `default_fuzzy_matching_enabled` — same

This avoids the need to manually configure each client while still allowing per-client overrides.
