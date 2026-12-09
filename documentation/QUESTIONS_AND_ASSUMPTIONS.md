# InvoiceCheck AI — Questions & Assumptions

## 1. Questions Asked (and Resolved During Development)

1. **What should happen when a document (such as a café receipt or fee receipt) omits a subtotal or tax amount?**
   - *Decision:* Missing `subtotal` or `tax_amount` must remain `null` and must **never** be assumed to equal `0.00`. Deterministic checks (`line_items_subtotal`, `grand_total_calculation`) record `skipped` with an explanation rather than failing falsely or silently calculating numbers.

2. **Should the AI fill in missing line-item unit prices or totals if quantity and amount are printed?**
   - *Decision:* No. AI extraction only extracts explicitly printed values and keeps missing fields `null`. Any arithmetic verification is performed deterministically in Python using `Decimal`.

3. **How should potential duplicate invoices be handled?**
   - *Decision:* Matching normalized vendor names (including similar vendor names such as `"Civic Supplies Pty Ltd"` vs. `"Civic Supplies Ltd"`) plus matching invoice numbers flag the invoice as `Potential Duplicate`, even when amounts differ. Potential duplicates are **never** automatically rejected; a human reviewer must either reject the invoice with a reason or record an explicit duplicate resolution justification before approval is permitted.
   - *Rule:* Same grand total alone (across different vendors or different invoice numbers) must **never** trigger a duplicate flag.

4. **Can an invoice with unresolved verification checks be approved?**
   - *Decision:* No. `POST /api/invoices/{id}/approve` blocks approval (`HTTP 400`) whenever extraction or verification is missing/stale, when any mandatory check fails or warns, or when duplicate matches are not explicitly resolved.

5. **How should uploaded files be served to the review UI?**
   - *Decision:* Uploaded documents are stored in a private server directory (`UPLOAD_DIR`) under generated UUID filenames. The backend never mounts `/uploads` publicly and never exposes `stored_file_path` in list/detail JSON responses; previews stream through `GET /api/invoices/{id}/file` with `Cache-Control: private, no-store` and `X-Content-Type-Options: nosniff`.

---

## 2. Questions I Would Still Ask a City Council Accounts Team

1. **Mandatory ERP / GL Fields:** Which internal fields (cost centre, purchase order requirement thresholds, supplier ABN/tax registration verification against an approved vendor master list) are mandatory before payment batch export?
2. **Mixed-Tax Invoices:** How should line items with mixed tax rates (e.g., GST-free fresh food + 10% GST catering service fees on one invoice) be represented and validated?
3. **Approval Thresholds & Segregation of Duties:** Above what monetary threshold does an invoice require secondary sign-off by a senior finance officer, and should the uploader be prevented from approving their own upload?
4. **Retention & Privacy Policy:** What retention window (e.g., 7 years for statutory council records) and PII redaction rules apply to supplier invoices and individual reimbursement receipts?
5. **Credit Notes & Partial Payments:** Should credit notes (`negative` totals) and part-paid statements be processed in the same queue or separated into distinct document types?

---

## 3. Assumptions Made

1. **Authentication is out of scope for the prototype:** User login and session management are not implemented. Every edit, duplicate resolution, approval, and rejection is attributed to `Demo User (unauthenticated)`, and this limitation is surfaced in the UI, API metadata, and documentation.
2. **Single currency per invoice:** Verification checks assume all monetary amounts on a single invoice share the same printed currency.
3. **Tolerance of `0.01`:** Rounding differences up to `0.01` (`VERIFICATION_ROUNDING_TOLERANCE`) pass arithmetic checks; differences above `0.01` fail and block approval.
4. **Hosted file persistence requires persistent disk or object storage:** Local disk storage (`UPLOAD_DIR`) works across restarts on a single persistent host or Render Persistent Disk (`/var/data/uploads`), whereas ephemeral container disks reset on redeploy; multi-instance production deployment would swap local disk reads/writes for private S3/R2 object storage.
5. **Tesseract English language pack (`eng`):** Local and Docker OCR configurations assume English-language invoices and receipts (`tesseract-ocr-eng`).
