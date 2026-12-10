# Challenge: The Invoice That Almost Got Paid - Pranav Roy

**Demo:** [Demo video link — to be added after recording]

---

## The problem, in my words

A city council accounts team receives supplier invoices and receipts in mixed formats—clean digital PDFs, scanned PDFs, and photographed JPG/PNG receipts. Manually re-keying vendor names, invoice numbers, line items, taxes, and totals into an accounting workflow is slow, error-prone, and makes it easy to miss arithmetic errors or pay the same supplier invoice twice.

**InvoiceCheck AI** automates the tedious extraction and deterministic checking work while keeping humans in charge of financial decisions:

> **AI extracts information, Python validates it, and humans make the final decision.**

Passing automated verification only means the configured arithmetic, required-field, date, and duplicate checks passed—it never certifies that an invoice is genuine or authorized for payment.

---

## Questions I asked (and the answers), and questions I'd still ask

See [documentation/QUESTIONS_AND_ASSUMPTIONS.md](documentation/QUESTIONS_AND_ASSUMPTIONS.md) for the full record. Summary:

- **Questions answered during design & build:**
  - *Should missing tax or subtotal be treated as zero?* No—receipts and tax-inclusive invoices often omit a separate subtotal or tax line; verification marks those checks `skipped` instead of assuming `0`.
  - *Should AI calculate missing line totals or fix bad math?* No—Gemini extracts only what is printed (leaving missing fields `null`), and deterministic Python (`Decimal`) checks whether the printed numbers add up.
  - *Should potential duplicates be auto-rejected?* No—legitimate reissues or separate billing cycles can share a reference; potential duplicates are flagged and require an explicit, recorded human resolution or rejection.
- **Questions I would still ask a council accounts team before production rollout:**
  - Which exact supplier fields and cost-centre/GL codes are mandatory for ERP export?
  - How should multi-tax-rate invoices (e.g., mixed GST-free and GST-taxable line items) be reconciled?
  - What identity provider (SSO / OAuth2 / OIDC) and role permissions (clerk vs. senior approver) are required?
  - What document retention period and S3/blob backup policy applies to council audit compliance?

---

## Assumptions I made

Full list in [documentation/QUESTIONS_AND_ASSUMPTIONS.md](documentation/QUESTIONS_AND_ASSUMPTIONS.md). Key assumptions:

- **No authentication in prototype:** User authentication is not implemented; review actions are recorded under `Demo User (unauthenticated)` until SSO/RBAC is added.
- **Single-currency per invoice:** Totals and arithmetic checks assume one primary currency printed per document.
- **Rounding tolerance:** Deterministic arithmetic checks use a configurable `Decimal("0.01")` tolerance (`VERIFICATION_ROUNDING_TOLERANCE`).
- **Private single-host or object storage:** Uploaded files must stay private (never served from a public static directory) and require a persistent volume or private object storage (S3/R2) in hosted environments rather than ephemeral container disk.

---

## What I built and how to run it

### Architecture Overview

```text
Next.js Frontend (Vercel / localhost:3000)
   ├── /                  Dashboard (counts & recent uploads)
   ├── /upload            Upload PDF/JPG/PNG (<= 10 MB, idempotency key)
   ├── /invoices          Invoice History (vendor/invoice # search & status filter)
   └── /invoices/[id]     Two-column Review UI (original preview | editable fields,
                          evidence highlights, verification warnings, duplicate
                          resolution, approve/reject & audit history)
          │
          ▼  REST + JSON / inline private file stream
FastAPI Backend (Render Docker / 127.0.0.1:8001)
   ├── InvoiceService          Magic-byte/MIME/size validation, private storage, SHA-256,
   │                           Idempotency-Key retry protection
   ├── TextExtractionService   PyMuPDF digital PDF text + Tesseract OCR fallback & EXIF fix
   ├── GeminiInvoiceDataService Structured JSON extraction via google-genai (null-safe)
   ├── InvoiceVerificationService Deterministic Decimal checks + vendor/number duplicate matching
   └── InvoiceReviewService    Persisted edits, auto re-verification, approval blocks, audit log
          │
          ▼  SQLAlchemy ORM + Alembic migrations
SQLite (local dev: backend/data/invoicecheck.db) / PostgreSQL (production DATABASE_URL)
```

### Technology Stack

- **Frontend:** Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS
- **Backend:** Python 3.12, FastAPI, Pydantic / pydantic-settings, Uvicorn
- **AI Extraction:** Google Gemini API via official `google-genai` SDK (`GEMINI_MODEL=gemini-3.1-flash-lite`)
- **Document & OCR Processing:** PyMuPDF (`pymupdf`), Pillow (`PIL`), `pytesseract`, Tesseract OCR (`5.5.5` tested locally; `tesseract-ocr` in Docker)
- **Database & Migrations:** SQLAlchemy 2.x ORM, Alembic, `psycopg[binary]`, SQLite (local), PostgreSQL (deployment)
- **Testing:** Pytest (`unittest` test suites), Node `--test`, ESLint, `next build`

### Design Choices

- **Two-stage extraction (OCR/PDF text → Gemini):** Separating text extraction from structured AI extraction makes OCR failures inspectable in the UI and lets tests verify deterministic verification independently of live LLM calls.
- **Strict `Decimal` arithmetic:** All monetary fields use `Decimal` in Pydantic and `Numeric(18, 4)` in SQLAlchemy—never floating-point `float`.
- **Append-only `review_history`:** Every edited field records `changed_field`, `previous_value`, `new_value`, `timestamp`, and `reviewer_identifier` in PostgreSQL/SQLite.
- **No unnecessary complexity:** No Kafka, microservices, vector databases, or chatbots.

### Local Setup Instructions

#### Prerequisites
- Python 3.10+ (tested with `3.12.16`)
- Node.js 18+ (tested with `v26.14.0`)
- Tesseract OCR (`tesseract` binary available on PATH or configured via `TESSERACT_CMD`)

#### 1. Backend (`127.0.0.1:8001`)

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp .env.example .env             # Windows PowerShell: Copy-Item .env.example .env
```

Edit `backend/.env` to set your `GEMINI_API_KEY`, `GEMINI_MODEL=gemini-3.1-flash-lite`, and `TESSERACT_CMD` (for example `/opt/homebrew/bin/tesseract` on macOS or `C:\Program Files\Tesseract-OCR\tesseract.exe` on Windows).

Run database migrations and start FastAPI:

```bash
alembic upgrade head
uvicorn app.main:app --reload --host 127.0.0.1 --port 8001
```

#### 2. Frontend (`localhost:3000`)

```bash
cd frontend
npm install
cp .env.example .env.local       # Windows PowerShell: Copy-Item .env.example .env.local
npm run dev
```

Open <http://localhost:3000>.

### Deployment Preparation (Render + Vercel)

Deployment configuration files are included (the application has been prepared and verified locally; live cloud deployment requires adding your Render/Vercel account secrets):

- **Backend on Render ([render.yaml](render.yaml) & [backend/Dockerfile](backend/Dockerfile)):**
  - Uses Docker (`python:3.12-slim` + `tesseract-ocr`), runs `alembic upgrade head` on startup, configures PostgreSQL via `DATABASE_URL`, checks `/health`, and sets `DEBUG=false`.
  - Set `GEMINI_API_KEY` and `CORS_ORIGINS` (your Vercel URL) in the Render dashboard.
  - Attach a Render Persistent Disk at `/var/data/uploads` (or swap storage to private S3/R2) so uploaded files persist across deploys.
- **Frontend on Vercel ([frontend/vercel.json](frontend/vercel.json)):**
  - Set Vercel Root Directory to `frontend` and configure `NEXT_PUBLIC_API_URL` to your Render backend URL.

### Environment Variables

#### Backend (`backend/.env`)

| Variable | Default / Example | Description |
| --- | --- | --- |
| `APP_NAME` | `InvoiceCheck AI API` | Service name returned in `/health` |
| `APP_ENV` | `development` | `development` or `production` |
| `DEBUG` | `true` (`false` in prod) | FastAPI debug mode |
| `CORS_ORIGINS` | `http://localhost:3000,http://127.0.0.1:3000` | Comma-separated allowed frontend origins |
| `UPLOAD_DIR` | `uploads` | Private server directory for uploaded files |
| `DATABASE_URL` | `sqlite:///data/invoicecheck.db` (if unset) | SQLAlchemy URL (`postgresql+psycopg://...` in production) |
| `MAX_UPLOAD_SIZE_MB` | `10` | Max upload size in MB |
| `TESSERACT_CMD` | `C:\Program Files\Tesseract-OCR\tesseract.exe` | Path to Tesseract executable (`/usr/bin/tesseract` in Docker) |
| `GEMINI_API_KEY` | *(secret)* | Google Gemini API key (server-side only; never commit) |
| `GEMINI_MODEL` | `gemini-3.1-flash-lite` | Gemini model ID |
| `GEMINI_TIMEOUT_SECONDS` | `30` | Timeout for Gemini API calls |
| `VERIFICATION_ROUNDING_TOLERANCE` | `0.01` | Tolerance for deterministic arithmetic checks |

#### Frontend (`frontend/.env.local`)

| Variable | Default | Description |
| --- | --- | --- |
| `NEXT_PUBLIC_API_URL` | `http://127.0.0.1:8001` | Base URL of the FastAPI backend |

### API Endpoints

- `GET /health` — Service and database connectivity check (`SELECT 1`)
- `POST /api/invoices/upload` — Upload PDF/JPG/PNG (<= 10 MB, signature + MIME validated, `Idempotency-Key` supported)
- `GET /api/invoices` — List/search invoices (`vendor`, `invoice_number`, `verification_status`)
- `GET /api/invoices/{invoice_id}` — Fetch single invoice summary
- `GET /api/invoices/{invoice_id}/file` — Stream original file inline with `Cache-Control: private, no-store` and `X-Content-Type-Options: nosniff`
- `GET /api/invoices/{invoice_id}/extraction-state` — Fetch saved text, structured data, verification, and review state
- `POST /api/invoices/{invoice_id}/extract-text` — Extract PDF selectable text and/or Tesseract OCR text
- `POST /api/invoices/{invoice_id}/extract-data` — Extract structured fields and evidence using Gemini
- `PUT /api/invoices/{invoice_id}/data` — Persist human edits, log field diffs, and automatically re-run verification
- `POST /api/invoices/{invoice_id}/verify` — Run deterministic verification & duplicate detection
- `POST /api/invoices/{invoice_id}/resolve-duplicate` — Record explicit justification for a potential duplicate
- `POST /api/invoices/{invoice_id}/approve` — Approve invoice (blocked if mandatory checks or duplicate flags are unresolved)
- `POST /api/invoices/{invoice_id}/reject` — Reject invoice with a mandatory recorded reason

---

## How I checked it works

See [documentation/VERIFICATION_LOG.md](documentation/VERIFICATION_LOG.md) for the complete 8-invoice verification log (`TC-01` through `TC-08`) and observed outputs.

- **Backend automated suite (`pytest -v`):** Verified all 68 tests passing (0 skipped, 0 failed), covering upload validation, PyMuPDF text extraction, live Tesseract 5.5.5 OCR, EXIF orientation handling, invalid/malformed/timeout AI handling (with deterministic mocks), `Decimal` arithmetic & date checks, similar-vendor & differing-amount duplicate matching, Alembic migrations (`upgrade`/`downgrade`/`upgrade`), restart persistence, database error handling, approval blocking, and append-only review history.
- **Frontend checks:** Verified `npm run lint` (0 errors), `node --test tests/api-error-handling.test.mjs` (10/10 passed), and `npm run build` (Next.js production build succeeded).

### Known Limitations

- **Authentication not implemented:** Review actions record `Demo User (unauthenticated)` until council SSO/RBAC is integrated.
- **Ephemeral cloud disks:** Local `UPLOAD_DIR` storage requires a persistent mounted volume on single-instance Render or private object storage (S3/R2) for multi-instance hosting.
- **OCR quality on degraded photos:** Heavily blurred or low-contrast images (observed in `TC-04`) yield unreadable OCR text and are intentionally left `null` for human rejection rather than guessed.
- **Automated AI tests use mocks:** Automated Pytest runs mock Gemini responses deterministically; live Gemini API accuracy depends on a valid `GEMINI_API_KEY` in `backend/.env`.

---

## How I used AI tools

- **Runtime AI (Gemini):** Used strictly for unstructured-text-to-JSON extraction (`POST /api/invoices/{id}/extract-data`) with `temperature=0.0`, Pydantic schema validation, verbatim evidence snippets, and explicit `null` for missing values. AI never performs accounting validation or approval decisions.
- **Development assistance:** Used AI coding assistance incrementally phase by phase (upload validation, OCR pipeline, Gemini integration, deterministic rules, review UI, SQLAlchemy/Alembic persistence, and Pytest verification) while reviewing every diff, fixing discovered bugs (such as JPEG EXIF orientation handling, SQLAlchemy session locking, and DB error responses), and running automated tests locally.

---

## What I'd do next with more time

1. **Private Object Storage (S3 / Cloudflare R2):** Replace local `UPLOAD_DIR` files with encrypted private S3/R2 buckets and backend-authorized streaming.
2. **Authentication & RBAC:** Add council SSO (OIDC/OAuth2) and separate `Accounts Clerk` vs. `Finance Approver` roles, plus dual-approval thresholds for high-value invoices.
3. **Image Preprocessing Option for Poor Photos:** Add optional deskewing, border cropping, and gentle upscaling for tilted/small-font receipt photographs when OCR confidence is low.
4. **CSV / ERP Export & Bulk Audit Report:** Export verified and approved invoices with line items and audit trails for direct import into council finance systems.
