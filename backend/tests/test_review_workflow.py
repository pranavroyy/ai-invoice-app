from datetime import date, datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import uuid

import pymupdf
import uvicorn

from app.core.config import Settings, get_settings
from app.main import create_app
from app.schemas.invoice import (
    FieldEvidence,
    InvoiceDataExtractionResponse,
    InvoiceExtractedData,
    InvoiceLineItem,
)
from app.services.extraction_storage import SqlExtractionStore
from app.services.review_service import DEFAULT_DEMO_REVIEWER


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _encode_multipart(
    field_name: str,
    filename: str,
    content_type: str,
    data: bytes,
) -> tuple[bytes, str]:
    boundary = f"----ReviewTest{uuid.uuid4().hex}"
    payload = b"".join(
        [
            f"--{boundary}\r\n".encode("utf-8"),
            f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'.encode(
                "utf-8"
            ),
            f"Content-Type: {content_type}\r\n\r\n".encode("utf-8"),
            data,
            f"\r\n--{boundary}--\r\n".encode("utf-8"),
        ]
    )
    return payload, f"multipart/form-data; boundary={boundary}"


def _make_pdf_bytes(text: str = "Corner Cafe Invoice #1001") -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text, fontsize=12)
    data = doc.tobytes()
    doc.close()
    return data


def _build_extraction(
    invoice_id: str,
    *,
    vendor_name: str | None = "Corner Cafe",
    invoice_number: str | None = "INV-1001",
    currency: str | None = "AUD",
    invoice_date: date | None = date(2026, 11, 15),
    due_date: date | None = date(2026, 12, 15),
    subtotal: Decimal | None = Decimal("100.00"),
    tax_amount: Decimal | None = Decimal("10.00"),
    grand_total: Decimal | None = Decimal("110.00"),
    line_items: list[InvoiceLineItem] | None = None,
) -> InvoiceDataExtractionResponse:
    items = (
        line_items
        if line_items is not None
        else [
            InvoiceLineItem(
                description="Catering Tray",
                quantity=Decimal("2"),
                unit_price=Decimal("50.00"),
                tax_rate=Decimal("10.0"),
                amount=Decimal("100.00"),
            )
        ]
    )
    return InvoiceDataExtractionResponse(
        invoice_id=invoice_id,
        extraction_status="completed",
        model_name="gemini-2.5-flash",
        extracted_at=datetime.now(timezone.utc),
        data=InvoiceExtractedData(
            vendor_name=vendor_name,
            vendor_address="3 Example Street",
            vendor_tax_id="ABN 112233445",
            invoice_number=invoice_number,
            invoice_date=invoice_date,
            due_date=due_date,
            currency=currency,
            purchase_order_number="PO-42",
            subtotal=subtotal,
            tax_amount=tax_amount,
            discount_amount=None,
            shipping_amount=None,
            grand_total=grand_total,
            line_items=items,
        ),
        evidence=[
            FieldEvidence(field_name="vendor_name", snippet="Corner Cafe"),
            FieldEvidence(field_name="grand_total", snippet="110.00"),
        ],
        warnings=[],
    )


class ReviewWorkflowHttpTests(unittest.TestCase):
    """End-to-end HTTP tests for Phase 5 editing, verification, approval, and rejection."""

    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self._temp_dir.name)
        self.test_settings = Settings(
            _env_file=None,
            upload_dir=str(self.temp_path / "uploads"),
            invoice_metadata_file=str(self.temp_path / "data" / "invoices.json"),
            extractions_dir=str(self.temp_path / "data" / "extractions"),
        )
        self.store = SqlExtractionStore(self.test_settings.resolved_database_url)

        self.app = create_app()
        self.app.dependency_overrides[get_settings] = lambda: self.test_settings

        self.port = _find_free_port()
        config = uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="error")
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()

        deadline = time.monotonic() + 5.0
        while not self.server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        if not self.server.started:
            self.fail("Uvicorn test server failed to start.")

        self.base_url = f"http://127.0.0.1:{self.port}"

    def tearDown(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=5.0)
        self.app.dependency_overrides.clear()
        self._temp_dir.cleanup()

    def _request_json(
        self,
        path: str,
        method: str = "GET",
        payload: dict[str, object] | None = None,
    ) -> tuple[int, dict[str, object]]:
        body: bytes | None = None
        headers: dict[str, str] = {"Accept": "application/json"}
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif method == "POST":
            body = b""

        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=body,
            method=method,
            headers=headers,
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def _request_raw(self, path: str) -> tuple[int, bytes, str | None]:
        req = urllib.request.Request(f"{self.base_url}{path}", method="GET")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.read(), resp.headers.get("Content-Type")
        except urllib.error.HTTPError as err:
            return err.code, err.read(), err.headers.get("Content-Type")

    def _upload_pdf(self, filename: str = "invoice.pdf") -> tuple[str, bytes]:
        pdf_bytes = _make_pdf_bytes()
        body, ctype = _encode_multipart("file", filename, "application/pdf", pdf_bytes)
        req = urllib.request.Request(
            f"{self.base_url}/api/invoices/upload",
            data=body,
            method="POST",
            headers={"Content-Type": ctype},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            self.assertEqual(resp.status, 201)
            uploaded = json.loads(resp.read().decode("utf-8"))
        return str(uploaded["id"]), pdf_bytes

    def test_file_preview_serves_original_bytes_and_404_when_missing(self) -> None:
        missing_status, _, _ = self._request_raw("/api/invoices/missing-id/file")
        self.assertEqual(missing_status, 404)

        invoice_id, original_bytes = self._upload_pdf("preview.pdf")
        file_status, file_bytes, content_type = self._request_raw(
            f"/api/invoices/{invoice_id}/file"
        )
        self.assertEqual(file_status, 200)
        self.assertEqual(content_type, "application/pdf")
        self.assertEqual(file_bytes, original_bytes)

    def test_edit_persists_re_verifies_and_allows_approval(self) -> None:
        invoice_id, original_bytes = self._upload_pdf("edit-flow.pdf")

        # Initial extraction has wrong grand_total (999.00 vs 110.00) -> Needs Review
        self.store.save_data_extraction(
            _build_extraction(invoice_id, grand_total=Decimal("999.00"))
        )
        ver_status, ver_body = self._request_json(
            f"/api/invoices/{invoice_id}/verify",
            method="POST",
        )
        self.assertEqual(ver_status, 200)
        self.assertEqual(ver_body["verification_status"], "Needs Review")

        # Approval must be blocked while arithmetic check fails
        blocked_status, blocked_body = self._request_json(
            f"/api/invoices/{invoice_id}/approve",
            method="POST",
            payload={},
        )
        self.assertEqual(blocked_status, 400)
        self.assertIn("unresolved verification issues", str(blocked_body["detail"]).lower())

        # Save corrected grand_total -> persists & automatically re-verifies to Verified
        edited_payload = {
            "vendor_name": "Corner Cafe",
            "vendor_address": "3 Example Street",
            "vendor_tax_id": "ABN 112233445",
            "invoice_number": "INV-1001",
            "invoice_date": "2026-11-15",
            "due_date": "2026-12-15",
            "currency": "AUD",
            "purchase_order_number": "PO-42",
            "subtotal": "100.00",
            "tax_amount": "10.00",
            "discount_amount": None,
            "shipping_amount": None,
            "grand_total": "110.00",
            "line_items": [
                {
                    "description": "Catering Tray",
                    "quantity": "2",
                    "unit_price": "50.00",
                    "tax_rate": "10.0",
                    "amount": "100.00",
                }
            ],
        }
        put_status, put_body = self._request_json(
            f"/api/invoices/{invoice_id}/data",
            method="PUT",
            payload=edited_payload,
        )
        self.assertEqual(put_status, 200)
        self.assertEqual(put_body["verification"]["verification_status"], "Verified")
        self.assertEqual(put_body["invoice"]["status"], "Pending Review")
        self.assertIn("grand_total", put_body["review"]["edited_fields"])
        self.assertEqual(put_body["review"]["last_edited_by"], DEFAULT_DEMO_REVIEWER)

        # Now approval succeeds and stores timestamp + reviewer
        app_status, app_body = self._request_json(
            f"/api/invoices/{invoice_id}/approve",
            method="POST",
            payload={"note": "Verified against receipt."},
        )
        self.assertEqual(app_status, 200)
        self.assertEqual(app_body["invoice"]["status"], "Approved")
        self.assertEqual(app_body["review"]["review_status"], "Approved")
        self.assertEqual(app_body["review"]["reviewed_by"], DEFAULT_DEMO_REVIEWER)
        self.assertIsNotNone(app_body["review"]["approved_at"])

        # State persists across reload and original uploaded file remains untouched
        state_status, state_body = self._request_json(
            f"/api/invoices/{invoice_id}/extraction-state"
        )
        self.assertEqual(state_status, 200)
        self.assertEqual(Decimal(str(state_body["data_extraction"]["data"]["grand_total"])), Decimal("110.00"))
        self.assertEqual(state_body["review"]["review_status"], "Approved")
        self.assertGreaterEqual(len(state_body["review"]["history"]), 3)

        _, stored_after, _ = self._request_raw(f"/api/invoices/{invoice_id}/file")
        self.assertEqual(stored_after, original_bytes)

    def test_potential_duplicate_requires_explicit_resolution_before_approval(self) -> None:
        first_id, _ = self._upload_pdf("first.pdf")
        self.store.save_data_extraction(
            _build_extraction(first_id, vendor_name="Acme Corp", invoice_number="INV-DUP-1")
        )

        dup_id, _ = self._upload_pdf("second.pdf")
        self.store.save_data_extraction(
            _build_extraction(dup_id, vendor_name="Acme Corp", invoice_number="INV-DUP-1")
        )
        ver_status, ver_body = self._request_json(
            f"/api/invoices/{dup_id}/verify",
            method="POST",
        )
        self.assertEqual(ver_status, 200)
        self.assertEqual(ver_body["verification_status"], "Potential Duplicate")

        # Cannot approve directly while duplicate flag is unresolved
        app_status, app_body = self._request_json(
            f"/api/invoices/{dup_id}/approve",
            method="POST",
            payload={},
        )
        self.assertEqual(app_status, 400)
        self.assertIn("duplicate", str(app_body["detail"]).lower())

        # Blank resolution reason rejected
        bad_res_status, _ = self._request_json(
            f"/api/invoices/{dup_id}/resolve-duplicate",
            method="POST",
            payload={"decision": "not_a_duplicate", "reason": "   "},
        )
        self.assertEqual(bad_res_status, 400)

        # Explicit resolution recorded -> approval now allowed
        res_status, res_body = self._request_json(
            f"/api/invoices/{dup_id}/resolve-duplicate",
            method="POST",
            payload={
                "decision": "legitimate_reissue",
                "reason": "Confirmed with Acme Corp accounts team as a separate monthly billing.",
            },
        )
        self.assertEqual(res_status, 200)
        self.assertTrue(res_body["review"]["duplicate_resolution"]["resolved"])

        ok_status, ok_body = self._request_json(
            f"/api/invoices/{dup_id}/approve",
            method="POST",
            payload={},
        )
        self.assertEqual(ok_status, 200)
        self.assertEqual(ok_body["review"]["review_status"], "Approved")

    def test_rejection_requires_reason_and_persists_timestamp(self) -> None:
        invoice_id, _ = self._upload_pdf("reject.pdf")
        self.store.save_data_extraction(
            _build_extraction(invoice_id, invoice_number=None)
        )
        self._request_json(f"/api/invoices/{invoice_id}/verify", method="POST")

        # Blank rejection reason fails
        bad_status, _ = self._request_json(
            f"/api/invoices/{invoice_id}/reject",
            method="POST",
            payload={"reason": "   "},
        )
        self.assertEqual(bad_status, 400)

        # Valid rejection reason succeeds even with unresolved verification warnings
        rej_status, rej_body = self._request_json(
            f"/api/invoices/{invoice_id}/reject",
            method="POST",
            payload={"reason": "Missing supplier invoice number; return to vendor."},
        )
        self.assertEqual(rej_status, 200)
        self.assertEqual(rej_body["invoice"]["status"], "Rejected")
        self.assertEqual(rej_body["review"]["review_status"], "Rejected")
        self.assertEqual(
            rej_body["review"]["rejection_reason"],
            "Missing supplier invoice number; return to vendor.",
        )
        self.assertIsNotNone(rej_body["review"]["rejected_at"])
        self.assertEqual(rej_body["review"]["reviewed_by"], DEFAULT_DEMO_REVIEWER)


if __name__ == "__main__":
    unittest.main()
