# InvoiceCheck AI

Invoice management application for **InvoiceCheck AI**, built with a Next.js (TypeScript + Tailwind CSS) frontend and a Python FastAPI backend communicating over REST.

## Project Structure

```text
ai-invoice app/
├── backend/
│   ├── app/
│   │   ├── api/            # FastAPI route handlers (/health, /api/invoices)
│   │   ├── core/           # Environment settings and configuration
│   │   ├── models/         # Domain models (InvoiceRecord)
│   │   ├── schemas/        # Pydantic request/response schemas
│   │   ├── services/       # Business logic and JSON metadata storage
│   │   └── main.py         # FastAPI app factory & CORS middleware
│   ├── uploads/            # Uploaded invoice files (ignored by git)
│   ├── data/               # Temporary JSON invoice metadata (ignored by git)
│   ├── .env.example
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── app/            # Next.js App Router pages (/, /upload, /invoices)
│   │   ├── components/     # Shared UI components (header, table, status badge)
│   │   └── lib/            # REST API client and formatting helpers
│   ├── .env.example
│   └── package.json
├── .gitignore
└── README.md
```

## Prerequisites

- **Python** 3.10+ (tested with 3.12)
- **Node.js** 18+ and **npm** (tested with Node 22 / npm 10)

---

## Local Setup & Running Both Applications

Run the backend and frontend in separate terminals.

### 1. Backend (FastAPI)

From the project root:

```powershell
cd backend
python -m venv .venv
```

Activate the virtual environment:

- **Windows (PowerShell):**
  ```powershell
  .\.venv\Scripts\Activate.ps1
  ```
- **macOS / Linux:**
  ```bash
  source .venv/bin/activate
  ```

Install dependencies and configure environment variables:

```powershell
pip install -r requirements.txt
Copy-Item .env.example .env   # On macOS/Linux: cp .env.example .env
```

Start the FastAPI development server on port `8001`:

```powershell
uvicorn app.main:app --reload --host 127.0.0.1 --port 8001
```

Verify the health endpoint at <http://127.0.0.1:8001/health> (or API docs at <http://127.0.0.1:8001/docs>).

### 2. Frontend (Next.js)

From a second terminal at the project root:

```powershell
cd frontend
npm install
Copy-Item .env.example .env.local   # On macOS/Linux: cp .env.example .env.local
```

Start the Next.js development server:

```powershell
npm run dev
```

Open <http://localhost:3000> in your browser:
- `/` — Accounts Dashboard (summary counts & recent uploads)
- `/upload` — Upload Invoice (drag-and-drop & file browser, PDF/JPG/JPEG/PNG up to 10 MB)
- `/invoices` — Invoice History table
- `/invoices/[id]` — Invoice Detail page with PDF text / OCR extraction, Gemini structured data extraction, and deterministic verification

---

## API Endpoints

- `GET /health` — Service health status
- `POST /api/invoices/upload` — Upload a single invoice (`PDF`, `JPG`, `JPEG`, `PNG`, max 10 MB)
- `GET /api/invoices` — List uploaded invoices (newest first)
- `GET /api/invoices/{invoice_id}` — Fetch details for a single invoice (`404` if missing)
- `GET /api/invoices/{invoice_id}/extraction-state` — Fetch saved text, structured data, and verification results
- `POST /api/invoices/{invoice_id}/extract-text` — Extract selectable PDF text and/or Tesseract OCR text page by page
- `POST /api/invoices/{invoice_id}/extract-data` — Extract structured invoice fields and line items from extracted text using Gemini
- `POST /api/invoices/{invoice_id}/verify` — Run deterministic required-field, arithmetic, date, and duplicate checks

---

## Environment Variables

### Backend (`backend/.env`)

| Variable | Default | Description |
| --- | --- | --- |
| `APP_NAME` | `InvoiceCheck AI API` | Service name returned in health checks |
| `APP_ENV` | `development` | Current runtime environment |
| `DEBUG` | `true` | Enables FastAPI debug mode |
| `CORS_ORIGINS` | `http://localhost:3000,http://127.0.0.1:3000` | Comma-separated list of allowed frontend origins |
| `UPLOAD_DIR` | `uploads` | Directory where uploaded files are stored |
| `INVOICE_METADATA_FILE` | `data/invoices.json` | Path to temporary JSON metadata store |
| `MAX_UPLOAD_SIZE_MB` | `10` | Maximum allowed upload size in megabytes |
| `TESSERACT_CMD` | `C:\Program Files\Tesseract-OCR\tesseract.exe` | Path to Tesseract OCR executable |
| `GEMINI_API_KEY` | *(required for Phase 3)* | Google Gemini API key (server-side only) |
| `GEMINI_MODEL` | `gemini-3.8-flash` | Gemini Flash model used for structured extraction |
| `GEMINI_TIMEOUT_SECONDS` | `30` | Timeout in seconds for Gemini API calls |
| `VERIFICATION_ROUNDING_TOLERANCE` | `0.01` | Rounding tolerance for deterministic arithmetic checks |

### Frontend (`frontend/.env.local`)

| Variable | Default | Description |
| --- | --- | --- |
| `NEXT_PUBLIC_API_URL` | `http://127.0.0.1:8001` | Base URL of the FastAPI backend |
