# InvoiceCheck AI — Verification Log

> [!NOTE]
> This log records **actual observed test runs** executed on **2026-12-09** against the sample fixtures in `backend/sample_invoices/` using:
> - **Phase 1 & 6 (Upload & Persistence):** Real FastAPI endpoints + SQLite (`alembic` revision `0001_initial_invoice_tables`).
> - **Phase 2 (Text & OCR Extraction):** Real `PyMuPDF` (`2.2`) and real `Tesseract 5.5.5` (`/opt/homebrew/bin/tesseract`).
> - **Phase 3 (AI Structured Extraction):** Deterministic mocked Gemini payloads in automated Pytest runs (`test_phase7_e2e_and_failures.py`). Live Google Gemini API calls were **not** executed in this verification run because automated tests do not rely on live LLM calls and no live `GEMINI_API_KEY` was supplied in the test environment.
> - **Phase 4 & 5 (Deterministic Verification & Human Review):** Real `InvoiceVerificationService` (`Decimal`, tolerance `0.01`) and `InvoiceReviewService` rules.

---

## Automated Test Summary

- **Backend (`pytest -v`):** **68 passed, 0 failed, 0 skipped** (run after final Phase 7 edits).
  - Covers PDF text extraction, scanned PDF OCR (live Tesseract), image OCR (live Tesseract + EXIF orientation), missing field handling, invalid AI JSON / schema / empty response / rate-limit / timeout failures, monetary `Decimal` calculations, date validation, duplicate detection (exact, similar vendor, differing amount), SQLite persistence & Alembic migrations, database error handling, approval blocking, append-only review history, and upload validation.
- **Frontend:**
  - `npm run lint` — **0 errors**.
  - `node --test tests/api-error-handling.test.mjs` — **10/10 passed**.
  - `npm run build` — **Next.js 16.5.1 production build succeeded**.

---

## Sample Invoice Verification Records

### TC-01 — Clean Digital Invoice (`01_clean_digital_invoice.pdf`)
- **Test ID:** `TC-01`
- **Document type:** Digital PDF (`application/pdf`, `3,292` bytes)
- **Expected values:**
  - Vendor: `Civic Supplies Pty Ltd`
  - Tax ID: `ABN 12 345 678 901`
  - Invoice Number: `CS-2026-001`
  - Invoice Date: `2026-10-15`, Due Date: `2026-11-15`
  - Currency: `AUD`, PO: `PO-401`
  - Line item: `Office Stationery Pack` (Qty `4`, Unit `50.00`, Amount `200.00`)
  - Subtotal: `200.00`, Tax: `20.00`, Grand Total: `220.00`
- **Actual extracted values:**
  - Phase 2 (`pdf_text`, status `completed`): Extracted exact clean text with all fields and totals intact.
  - Phase 3 (deterministic mocked Gemini payload): Matched expected values (`200.00`, `20.00`, `220.00`).
- **Extraction errors:** None.
- **Verification warnings:** None (`all_checks` passed: `required_fields`, `line_items_subtotal`, `grand_total_calculation`, `date_validation`, `duplicate_detection`).
- **Manual verification method:** Automated HTTP end-to-end test (`test_eight_sample_invoices_end_to_end_pipeline`) + direct `TextExtractionService` output inspection + SQLite persistence check.
- **Final outcome:** `Verified` (eligible for human approval).

---

### TC-02 — Scanned Invoice (`02_scanned_invoice.pdf`)
- **Test ID:** `TC-02`
- **Document type:** Scanned PDF containing embedded PNG image, 0 selectable PDF characters (`application/pdf`, `1,501,184` bytes)
- **Expected values:**
  - Vendor: `Harbour Maintenance Co`
  - Invoice Number: `HM-2026-044`
  - Invoice Date: `2026-11-02`, Due Date: `2026-12-02`
  - Currency: `AUD`
  - Line item: `Park Bench Repair` (`1 x 300.00 = 300.00`)
  - Subtotal: `300.00`, Tax: `30.00`, Grand Total: `330.00`
- **Actual extracted values:**
  - Phase 2 (`ocr` via Tesseract `5.5.5`, status `completed`): Recognized all lines accurately (`Harbour Maintenance Co`, `HM-2026-044`, `2026-11-02`, `2026-12-02`, `AUD`, `Park Bench Repair 1x 300.00 300.00`, `300.00`, `30.00`, `330.00`; minor whitespace drop in `1x 300.00`).
  - Phase 3 (deterministic mocked Gemini payload): Matched expected values.
- **Extraction errors:** None.
- **Verification warnings:** None.
- **Manual verification method:** Automated HTTP end-to-end test with real PyMuPDF rendering + real Tesseract OCR + direct OCR stdout inspection.
- **Final outcome:** `Verified`.

---

### TC-03 — JPG Receipt Invoice (`03_jpg_receipt_invoice.jpg`)
- **Test ID:** `TC-03`
- **Document type:** Rotated JPG receipt on dark wooden-colored margin (`image/jpeg`, `71,085` bytes, `-2°` clockwise tilt)
- **Expected values:**
  - Vendor: `Corner Cafe`, Address: `3 Example Street, Sampleton`, Tax ID: `SPECIMEN-TAX-0003`
  - Receipt/Invoice Number: `2026-0918-0457`, Date: `2026-09-18`, Currency: `INR`
  - Line items: `Masala chai` (`2`, `80.00`), `Filter coffee` (`1`, `55.00`), `Veg sandwich` (`2`, `180.00`), `Banana bread` (`1`, `65.00`)
  - Tax: `18.10` (`incl. GST 5%`), Grand Total: `380.00`
- **Actual extracted values:**
  - Phase 2 (`image_ocr` via Tesseract `5.5.5` with `--oem 3 --psm 6`, status `completed`): Recognized all lines and exact monetary numbers (`80.00`, `55.00`, `180.00`, `65.00`, `380.00`, `18.10`), with minor merged spacing on `2xMasalachai` and `1xBananabread`.
  - Phase 3 (deterministic mocked Gemini payload): Matched expected values (`subtotal: null`, `tax_amount: 18.10`, `grand_total: 380.00`).
- **Extraction errors:** Minor word-spacing merge (`Masalachai`, `Bananabread`) in raw OCR output.
- **Verification warnings:** None (`line_items_subtotal` and `grand_total_calculation` cleanly `skipped` because `subtotal` is absent on the receipt and is not assumed to be zero).
- **Manual verification method:** Automated HTTP end-to-end test with real Tesseract `--oem 3 --psm 6` + direct OCR output inspection.
- **Final outcome:** `Verified` (human review verifies line item labels against original image preview).

---

### TC-04 — Blurry Invoice (`04_blurry_invoice.jpg`)
- **Test ID:** `TC-04`
- **Document type:** Degraded, low-contrast, blurred JPG (`image/jpeg`, `3,594` bytes)
- **Expected values:**
  - Printed text on receipt before blur: `Greenfield Bakery`, `GB-881`, `2026-10-03`, `45.50`
  - Expected system behavior: OCR degrades visibly, fields remain `null` rather than invented, approval is blocked, and clerk rejects with reason.
- **Actual extracted values:**
  - Phase 2 (`image_ocr` via Tesseract `5.5.5`, status `completed`): Raw OCR output degraded to unreadable punctuation/fragments (`— an,`, `— aa`, `_——a`, `ah a`).
  - Phase 3 (deterministic mocked Gemini payload for garbled OCR): `vendor_name: null`, `invoice_number: null`, `grand_total: null`, `line_items: []`, warnings: `["OCR text is blurry and incomplete.", "Vendor name was not found...", "Invoice number was not found...", "Grand total was not found..."]`.
- **Extraction errors:** OCR unreadable due to image blur and low contrast (expected failure mode).
- **Verification warnings:** `required_fields` (`warning`: missing vendor name, invoice number, currency, grand total); `line_items_subtotal`, `grand_total_calculation`, `date_validation`, `duplicate_detection` `skipped`.
- **Manual verification method:** Automated HTTP end-to-end test + direct Tesseract OCR inspection + verification of `POST /approve` returning `400` and `POST /reject` requiring reason and succeeding (`200`).
- **Final outcome:** `Needs Review` → approval blocked (`400`) → `Rejected` with recorded reason (`"Unreadable blurry photograph; request clearer scan."`).

---

### TC-05 — Invoice With Missing Invoice Number (`05_missing_number_invoice.pdf`)
- **Test ID:** `TC-05`
- **Document type:** Digital PDF (`application/pdf`, `2,142` bytes)
- **Expected values:**
  - Vendor: `Northside Catering`, Date: `2026-11-10`, Currency: `AUD`
  - Invoice Number: `null` (omitted on document)
  - Line item: `Council Workshop Lunch` (`150.00`), Subtotal: `150.00`, Tax: `15.00`, Grand Total: `165.00`
- **Actual extracted values:**
  - Phase 2 (`pdf_text`): Extracted all printed text cleanly; confirmed no invoice number exists.
  - Phase 3 (deterministic mocked Gemini payload): `invoice_number: null` with warning `"Invoice number was not found in the extracted text."`.
- **Extraction errors:** None.
- **Verification warnings:** `required_fields` (`warning`: `"Missing required field(s): Invoice number."`); `duplicate_detection` `skipped` because invoice number is missing.
- **Manual verification method:** Automated HTTP end-to-end test + direct PDF extraction inspection.
- **Final outcome:** `Needs Review` (approval blocked until invoice number is supplied or invoice is rejected).

---

### TC-06 — Invoice With Incorrect Total (`06_incorrect_total_invoice.pdf`)
- **Test ID:** `TC-06`
- **Document type:** Digital PDF (`application/pdf`, `2,408` bytes)
- **Expected values:**
  - Vendor: `Metro Electrical Services`, Invoice Number: `ME-2026-077`
  - Subtotal: `100.00`, Tax: `10.00`, Printed Grand Total: `125.00` (expected arithmetic sum `110.00`, mismatch `15.00`)
- **Actual extracted values:**
  - Phase 2 (`pdf_text`): Extracted `Subtotal: 100.00`, `Tax: 10.00`, `Grand Total: 125.00`.
  - Phase 3 (deterministic mocked Gemini payload): Preserved printed `125.00` without silently altering it.
- **Extraction errors:** None.
- **Verification warnings / failures:** `grand_total_calculation` **failed** (`"Grand total mismatch: subtotal (100.00) + tax (10.00) + shipping (0) - discount (0) = 110.00, but grand total is 125.00 (difference 15.00)."`).
- **Manual verification method:** Automated HTTP end-to-end test + arithmetic check output inspection.
- **Final outcome:** `Needs Review` (approval blocked until corrected or rejected).

---

### TC-07 — Duplicate Invoice With Similar Vendor Name (`07_duplicate_invoice.pdf`)
- **Test ID:** `TC-07`
- **Document type:** Digital PDF (`application/pdf`, `2,796` bytes) compared against stored `TC-01` (`Civic Supplies Pty Ltd`, `CS-2026-001`)
- **Expected values:**
  - Vendor: `Civic Supplies Ltd` (similar to `Civic Supplies Pty Ltd`), Invoice Number: `CS-2026-001`, Grand Total: `220.00`
  - Expected outcome: Flagged as `Potential Duplicate`, NOT auto-rejected.
- **Actual extracted values:**
  - Phase 2 (`pdf_text`): Extracted `Civic Supplies Ltd`, `CS-2026-001`, `220.00`.
  - Phase 3 (deterministic mocked Gemini payload): Matched expected values.
- **Extraction errors:** None.
- **Verification warnings / failures:** `duplicate_detection` **failed** with match against `TC-01` (`"Similar vendor name and matching invoice number; matching grand total; matching invoice date."`).
- **Manual verification method:** Automated HTTP end-to-end test (`test_eight_sample_invoices_end_to_end_pipeline`) + DB duplicate tests (`test_duplicate_detection_against_db_similar_vendor_and_differing_amount`).
- **Final outcome:** `Potential Duplicate` (status stayed `Pending Review`, not auto-rejected; approval blocked unless explicitly resolved with justification).

---

### TC-08 — Multi-Line Invoice With Shipping & Discount (`08_multi_line_invoice.pdf`)
- **Test ID:** `TC-08`
- **Document type:** Digital PDF (`application/pdf`, `3,739` bytes)
- **Expected values:**
  - Vendor: `Southern Roadworks Ltd`, Invoice Number: `SR-2026-309`, Currency: `AUD`
  - 4 line items: `152.50 + 110.50 + 120.00 + 117.00 = 500.00`
  - Subtotal: `500.00`, Tax: `50.00`, Shipping: `25.00`, Discount: `15.00`, Grand Total: `560.00` (`500 + 50 + 25 - 15 = 560.00`)
- **Actual extracted values:**
  - Phase 2 (`pdf_text`): Extracted all 4 line items and all summary totals cleanly.
  - Phase 3 (deterministic mocked Gemini payload): Preserved all 4 line items with `Decimal` precision (`15.25`, `22.10`, `152.50`, `110.50`, `120.00`, `117.00`).
- **Extraction errors:** None.
- **Verification warnings:** None (`line_items_subtotal` and `grand_total_calculation` passed within `0.01` tolerance).
- **Manual verification method:** Automated HTTP end-to-end test.
- **Final outcome:** `Verified`.

---

## Bugs Found & Fixed During Phase 7
1. **Cross-platform Tesseract path in OCR integration tests:** [test_text_extraction_ocr_integration.py](file:///Users/arshraj/Desktop/ai-invoice-app-main/backend/tests/test_text_extraction_ocr_integration.py) previously hardcoded `C:\Program Files\Tesseract-OCR\tesseract.exe`, causing all 6 real OCR integration tests to skip on macOS/Linux. Updated to resolve `tesseract` via `shutil.which` and standard paths; all 6 integration tests now execute and pass.
2. **JPG EXIF orientation ignored during image OCR:** [text_extraction_service.py](file:///Users/arshraj/Desktop/ai-invoice-app-main/backend/app/services/text_extraction_service.py) previously loaded raw JPEG pixel orientation without applying EXIF orientation tags. Added `ImageOps.exif_transpose(opened)` in `_extract_from_image` and added `test_exif_transposed_jpg_is_oriented_before_ocr`.
3. **Database error handling:** Added a `SQLAlchemyError` exception handler in [main.py](file:///Users/arshraj/Desktop/ai-invoice-app-main/backend/app/main.py) so database failures return a clean HTTP `500` JSON error without leaking DSN/credentials or silently succeeding, and verified orphan upload cleanup in `test_database_errors_fail_loudly_without_orphan_files_or_silent_success`.

## Known Limitations
- **Live Gemini API:** Automated tests mock Gemini deterministically; live Gemini extraction quality depends on `GEMINI_API_KEY` and `GEMINI_MODEL=gemini-3.1-flash-lite` in `backend/.env`.
- **Blurry / low-contrast photos:** As observed in `TC-04`, severely blurred or low-contrast images produce unreadable OCR text; the system intentionally leaves fields `null` and routes the invoice to `Needs Review` / rejection rather than guessing.
- **Prototype authentication:** User authentication is not implemented; review actions record `Demo User (unauthenticated)`.
