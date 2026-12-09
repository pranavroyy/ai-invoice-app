from datetime import date, datetime, timedelta, timezone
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

from fastapi import HTTPException
import pymupdf
import uvicorn

from app.core.config import Settings, get_settings
from app.main import create_app
from app.models.invoice import InvoiceRecord
from app.schemas.invoice import (
    InvoiceDataExtractionResponse,
    InvoiceExtractedData,
    InvoiceLineItem,
)
from app.services.extraction_storage import JsonExtractionStore, SqlExtractionStore
from app.services.invoice_storage import JsonInvoiceRepository
from app.services.verification_service import InvoiceVerificationService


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
    boundary = f"----VerifyTest{uuid.uuid4().hex}"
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


def _make_pdf_bytes(text: str = "Test Invoice PDF") -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text, fontsize=12)
    data = doc.tobytes()
    doc.close()
    return data


def _build_extraction(
    invoice_id: str,
    *,
    vendor_name: str | None = "Metro Office Supplies",
    invoice_number: str | None = "INV-1001",
    currency: str | None = "AUD",
    invoice_date: date | None = date(2026, 11, 15),
    due_date: date | None = date(2026, 12, 15),
    subtotal: Decimal | None = Decimal("100.00"),
    tax_amount: Decimal | None = Decimal("10.00"),
    discount_amount: Decimal | None = Decimal("5.00"),
    shipping_amount: Decimal | None = Decimal("15.00"),
    grand_total: Decimal | None = Decimal("120.00"),
    line_items: list[InvoiceLineItem] | None = None,
) -> InvoiceDataExtractionResponse:
    items = (
        line_items
        if line_items is not None
        else [
            InvoiceLineItem(
                description="Copy Paper",
                quantity=Decimal("2"),
                unit_price=Decimal("50.00"),
                tax_rate=Decimal("10.00"),
                amount=Decimal("100.00"),
            )
        ]
    )
    return InvoiceDataExtractionResponse(
        invoice_id=invoice_id,
        extraction_status="completed",
        model_name="gemini-3.8-flash",
        extracted_at=datetime.now(timezone.utc),
        data=InvoiceExtractedData(
            vendor_name=vendor_name,
            invoice_number=invoice_number,
            currency=currency,
            invoice_date=invoice_date,
            due_date=due_date,
            subtotal=subtotal,
            tax_amount=tax_amount,
            discount_amount=discount_amount,
            shipping_amount=shipping_amount,
            grand_total=grand_total,
            line_items=items,
        ),
        evidence=[],
        warnings=[],
    )


class VerificationEngineUnitTests(unittest.TestCase):
    """Tests all deterministic invoice verification rules independently of Gemini."""

    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self._temp_dir.name)
        self.settings = Settings(
            upload_dir=str(self.temp_path / "uploads"),
            invoice_metadata_file=str(self.temp_path / "data" / "invoices.json"),
            extractions_dir=str(self.temp_path / "data" / "extractions"),
            verification_rounding_tolerance=Decimal("0.01"),
        )
        self.repo = JsonInvoiceRepository(self.settings.metadata_path)
        self.store = JsonExtractionStore(self.settings.extractions_path)
        self.service = InvoiceVerificationService(self.settings)
        self.ref_date = date(2026, 12, 8)

    def tearDown(self) -> None:
        self._temp_dir.cleanup()

    def _add_invoice(
        self,
        invoice_id: str,
        extraction: InvoiceDataExtractionResponse | None,
    ) -> InvoiceDataExtractionResponse | None:
        record = InvoiceRecord(
            id=invoice_id,
            original_filename=f"{invoice_id}.pdf",
            stored_filename=f"{invoice_id}.pdf",
            file_type="PDF",
            content_type="application/pdf",
            file_size=100,
            uploaded_at=datetime.now(timezone.utc),
            status="Uploaded",
        )
        self.repo.add(record)
        if extraction is not None:
            self.store.save_data_extraction(extraction)
        return extraction

    def _verify(self, invoice_id: str, extraction: InvoiceDataExtractionResponse | None):
        return self.service.verify_invoice(
            invoice_id=invoice_id,
            data_extraction=extraction,
            existing_invoices=self.repo.list_all(),
            get_data_extraction=self.store.get_data_extraction,
            reference_date=self.ref_date,
        )

    def test_01_complete_valid_invoice(self) -> None:
        ext = self._add_invoice("inv-1", _build_extraction("inv-1"))
        res = self._verify("inv-1", ext)

        self.assertEqual(res.verification_status, "Verified")
        self.assertEqual(len(res.checks_failed), 0)
        self.assertEqual(len(res.warnings), 0)
        self.assertEqual(len(res.checks_passed), 5)
        self.assertEqual(res.duplicate_matches, [])

    def test_02_missing_vendor_name(self) -> None:
        ext = self._add_invoice("inv-2", _build_extraction("inv-2", vendor_name=None))
        res = self._verify("inv-2", ext)

        self.assertEqual(res.verification_status, "Needs Review")
        self.assertTrue(any(w.check_name == "required_fields" for w in res.warnings))
        self.assertTrue(any(s.check_name == "duplicate_detection" for s in res.checks_skipped))

    def test_03_missing_invoice_number(self) -> None:
        ext = self._add_invoice("inv-3", _build_extraction("inv-3", invoice_number=None))
        res = self._verify("inv-3", ext)

        self.assertEqual(res.verification_status, "Needs Review")
        self.assertTrue(any(w.check_name == "required_fields" for w in res.warnings))
        self.assertTrue(any(s.check_name == "duplicate_detection" for s in res.checks_skipped))

    def test_04_missing_grand_total(self) -> None:
        ext = self._add_invoice("inv-4", _build_extraction("inv-4", grand_total=None))
        res = self._verify("inv-4", ext)

        self.assertEqual(res.verification_status, "Needs Review")
        self.assertTrue(any(w.check_name == "required_fields" for w in res.warnings))
        self.assertTrue(any(s.check_name == "grand_total_calculation" for s in res.checks_skipped))

    def test_05_correct_arithmetic_including_rounding_tolerance(self) -> None:
        ext = self._add_invoice(
            "inv-5",
            _build_extraction(
                "inv-5",
                subtotal=Decimal("100.00"),
                tax_amount=Decimal("10.00"),
                shipping_amount=Decimal("5.00"),
                discount_amount=Decimal("2.00"),
                grand_total=Decimal("113.01"),  # within 0.01 tolerance
                line_items=[
                    InvoiceLineItem(description="A", amount=Decimal("60.00")),
                    InvoiceLineItem(description="B", amount=Decimal("40.00")),
                ],
            ),
        )
        res = self._verify("inv-5", ext)

        self.assertEqual(res.verification_status, "Verified")
        passed_names = {c.check_name for c in res.checks_passed}
        self.assertIn("line_items_subtotal", passed_names)
        self.assertIn("grand_total_calculation", passed_names)

    def test_06_incorrect_line_item_sum(self) -> None:
        ext = self._add_invoice(
            "inv-6",
            _build_extraction(
                "inv-6",
                subtotal=Decimal("100.00"),
                tax_amount=Decimal("10.00"),
                shipping_amount=None,
                discount_amount=None,
                grand_total=Decimal("110.00"),
                line_items=[
                    InvoiceLineItem(description="A", amount=Decimal("40.00")),
                    InvoiceLineItem(description="B", amount=Decimal("50.00")),
                ],
            ),
        )
        res = self._verify("inv-6", ext)

        self.assertEqual(res.verification_status, "Needs Review")
        self.assertEqual([c.check_name for c in res.checks_failed], ["line_items_subtotal"])

    def test_07_incorrect_grand_total(self) -> None:
        ext = self._add_invoice(
            "inv-7",
            _build_extraction(
                "inv-7",
                subtotal=Decimal("100.00"),
                tax_amount=Decimal("10.00"),
                shipping_amount=None,
                discount_amount=None,
                grand_total=Decimal("125.00"),
            ),
        )
        res = self._verify("inv-7", ext)

        self.assertEqual(res.verification_status, "Needs Review")
        self.assertEqual([c.check_name for c in res.checks_failed], ["grand_total_calculation"])

    def test_08_missing_tax_or_subtotal_skipped_not_assumed_zero(self) -> None:
        ext_no_tax = self._add_invoice(
            "inv-8a",
            _build_extraction(
                "inv-8a",
                invoice_number="INV-8A",
                subtotal=Decimal("100.00"),
                tax_amount=None,
                grand_total=Decimal("110.00"),
            ),
        )
        res_no_tax = self._verify("inv-8a", ext_no_tax)
        self.assertEqual(res_no_tax.verification_status, "Verified")
        self.assertEqual(len(res_no_tax.checks_failed), 0)
        self.assertTrue(
            any(s.check_name == "grand_total_calculation" for s in res_no_tax.checks_skipped)
        )

        ext_no_sub = self._add_invoice(
            "inv-8b",
            _build_extraction(
                "inv-8b",
                invoice_number="INV-8B",
                subtotal=None,
                tax_amount=Decimal("10.00"),
                grand_total=Decimal("110.00"),
            ),
        )
        res_no_sub = self._verify("inv-8b", ext_no_sub)
        self.assertEqual(res_no_sub.verification_status, "Verified")
        skipped_names = {s.check_name for s in res_no_sub.checks_skipped}
        self.assertIn("line_items_subtotal", skipped_names)
        self.assertIn("grand_total_calculation", skipped_names)

    def test_09_due_date_before_invoice_date(self) -> None:
        ext = self._add_invoice(
            "inv-9",
            _build_extraction(
                "inv-9",
                invoice_date=date(2026, 11, 20),
                due_date=date(2026, 11, 10),
            ),
        )
        res = self._verify("inv-9", ext)

        self.assertEqual(res.verification_status, "Needs Review")
        date_warnings = [w for w in res.warnings if w.check_name == "date_validation"]
        self.assertEqual(len(date_warnings), 1)
        self.assertIn("earlier than invoice date", date_warnings[0].message.lower())

    def test_10_future_invoice_date(self) -> None:
        ext = self._add_invoice(
            "inv-10",
            _build_extraction(
                "inv-10",
                invoice_date=self.ref_date + timedelta(days=10),
                due_date=self.ref_date + timedelta(days=40),
            ),
        )
        res = self._verify("inv-10", ext)

        self.assertEqual(res.verification_status, "Needs Review")
        date_warnings = [w for w in res.warnings if w.check_name == "date_validation"]
        self.assertEqual(len(date_warnings), 1)
        self.assertIn("future", date_warnings[0].message.lower())

    def test_11_exact_duplicate_invoice(self) -> None:
        self._add_invoice("inv-orig", _build_extraction("inv-orig"))
        ext_dup = self._add_invoice("inv-dup", _build_extraction("inv-dup"))

        res = self._verify("inv-dup", ext_dup)
        self.assertEqual(res.verification_status, "Potential Duplicate")
        self.assertEqual(len(res.duplicate_matches), 1)
        self.assertEqual(res.duplicate_matches[0].invoice_id, "inv-orig")
        self.assertTrue(res.duplicate_matches[0].amount_matches)
        self.assertTrue(res.duplicate_matches[0].date_matches)

    def test_12_same_vendor_different_invoice_number(self) -> None:
        self._add_invoice("inv-12a", _build_extraction("inv-12a", invoice_number="INV-2001"))
        ext_b = self._add_invoice("inv-12b", _build_extraction("inv-12b", invoice_number="INV-2002"))

        res = self._verify("inv-12b", ext_b)
        self.assertEqual(res.verification_status, "Verified")
        self.assertEqual(res.duplicate_matches, [])

    def test_13_same_amount_different_vendor(self) -> None:
        self._add_invoice(
            "inv-13a",
            _build_extraction("inv-13a", vendor_name="Alpha Services", grand_total=Decimal("120.00")),
        )
        ext_b = self._add_invoice(
            "inv-13b",
            _build_extraction("inv-13b", vendor_name="Beta Logistics", grand_total=Decimal("120.00")),
        )

        res = self._verify("inv-13b", ext_b)
        self.assertEqual(res.verification_status, "Verified")
        self.assertEqual(res.duplicate_matches, [])

    def test_14_same_amount_different_invoice_number(self) -> None:
        self._add_invoice(
            "inv-14a",
            _build_extraction("inv-14a", invoice_number="INV-301", grand_total=Decimal("120.00")),
        )
        ext_b = self._add_invoice(
            "inv-14b",
            _build_extraction("inv-14b", invoice_number="INV-302", grand_total=Decimal("120.00")),
        )

        res = self._verify("inv-14b", ext_b)
        self.assertEqual(res.verification_status, "Verified")
        self.assertEqual(res.duplicate_matches, [])

    def test_15_vendor_names_different_capitalization_and_punctuation(self) -> None:
        self._add_invoice(
            "inv-15a",
            _build_extraction(
                "inv-15a",
                vendor_name="O'Reilly & Sons, Pty. Ltd.",
                invoice_number="INV-500",
            ),
        )
        ext_b = self._add_invoice(
            "inv-15b",
            _build_extraction(
                "inv-15b",
                vendor_name="  oreilly  sons pty ltd ",
                invoice_number="inv 500",
            ),
        )

        res = self._verify("inv-15b", ext_b)
        self.assertEqual(res.verification_status, "Potential Duplicate")
        self.assertEqual(len(res.duplicate_matches), 1)
        self.assertEqual(res.duplicate_matches[0].invoice_id, "inv-15a")

    def test_16_invoice_verified_without_any_duplicate(self) -> None:
        ext = self._add_invoice("inv-16", _build_extraction("inv-16", invoice_number="UNIQUE-99"))
        res = self._verify("inv-16", ext)

        self.assertEqual(res.verification_status, "Verified")
        self.assertEqual(res.duplicate_matches, [])
        dup_check = next(c for c in res.checks_passed if c.check_name == "duplicate_detection")
        self.assertEqual(dup_check.status, "passed")

    def test_requires_phase3_extraction(self) -> None:
        with self.assertRaises(HTTPException) as ctx:
            self._verify("inv-no-phase3", None)
        self.assertEqual(ctx.exception.status_code, 400)


class VerificationEndpointHttpTests(unittest.TestCase):
    """HTTP tests for POST /api/invoices/{invoice_id}/verify."""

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

    def _request(
        self,
        path: str,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
    ) -> tuple[int, dict[str, object]]:
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=body if body is not None else (b"" if method == "POST" else None),
            method=method,
            headers=headers or {},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def test_verify_endpoint_workflow_and_errors(self) -> None:
        # 404 on nonexistent invoice
        status_code, _ = self._request("/api/invoices/missing-id/verify", method="POST")
        self.assertEqual(status_code, 404)

        # Upload real PDF
        body, ctype = _encode_multipart("file", "inv.pdf", "application/pdf", _make_pdf_bytes())
        up_status, uploaded = self._request(
            "/api/invoices/upload",
            method="POST",
            headers={"Content-Type": ctype},
            body=body,
        )
        self.assertEqual(up_status, 201)
        invoice_id = str(uploaded["id"])

        # 400 when Phase 3 extraction has not run yet
        pre_status, pre_body = self._request(f"/api/invoices/{invoice_id}/verify", method="POST")
        self.assertEqual(pre_status, 400)
        self.assertIn("extract invoice data first", str(pre_body["detail"]).lower())

        # Save Phase 3 extraction, then verify -> 200 Verified + persisted in extraction-state
        self.store.save_data_extraction(_build_extraction(invoice_id))
        ver_status, ver_body = self._request(f"/api/invoices/{invoice_id}/verify", method="POST")
        self.assertEqual(ver_status, 200)
        self.assertEqual(ver_body["invoice_id"], invoice_id)
        self.assertEqual(ver_body["verification_status"], "Verified")
        self.assertEqual(len(ver_body["checks_passed"]), 5)

        state_status, state_body = self._request(f"/api/invoices/{invoice_id}/extraction-state")
        self.assertEqual(state_status, 200)
        self.assertIsNotNone(state_body["verification"])


if __name__ == "__main__":
    unittest.main()
