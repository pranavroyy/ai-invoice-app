from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import socket
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
import urllib.error
import urllib.request
import uuid

from google.genai import errors as genai_errors
import pymupdf
import uvicorn

from app.api.invoices import get_gemini_extraction_service
from app.core.config import Settings, get_settings
from app.main import create_app
from app.schemas.invoice import ExtractedPage, InvoiceTextExtractionResponse
from app.services.extraction_storage import SqlExtractionStore
from app.services.gemini_extraction_service import GeminiInvoiceDataService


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
    boundary = f"----GeminiTest{uuid.uuid4().hex}"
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


def _make_digital_pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text, fontsize=12)
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


class _StubModels:
    def __init__(self, behavior):
        self._behavior = behavior
        self.calls: list[dict[str, object]] = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        return self._behavior(**kwargs)


class _StubClient:
    def __init__(self, behavior):
        self.models = _StubModels(behavior)


class GeminiExtractionTests(unittest.TestCase):
    """End-to-end and service tests for Phase 3 Gemini structured extraction."""

    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self._temp_dir.name)
        self.test_settings = Settings(
            _env_file=None,
            upload_dir=str(self.temp_path / "uploads"),
            invoice_metadata_file=str(self.temp_path / "data" / "invoices.json"),
            extractions_dir=str(self.temp_path / "data" / "extractions"),
            gemini_api_key="fake-test-secret-key-do-not-leak",
            gemini_model="gemini-3.8-flash",
            gemini_timeout_seconds=15,
        )
        self.extraction_store = SqlExtractionStore(
            self.test_settings.resolved_database_url
        )

        self._gemini_behavior = lambda **_kwargs: SimpleNamespace(text="{}")
        self.app = create_app()
        self.app.dependency_overrides[get_settings] = lambda: self.test_settings
        self.app.dependency_overrides[get_gemini_extraction_service] = (
            lambda: GeminiInvoiceDataService(
                settings=self.test_settings,
                client_factory=lambda _key, _timeout: _StubClient(self._gemini_behavior),
            )
        )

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

    def _upload_digital_invoice(self, text: str = "ACME SUPPLIES INV-2026-001 TOTAL 110.00") -> str:
        pdf_bytes = _make_digital_pdf_bytes(text)
        body, ctype = _encode_multipart("file", "invoice.pdf", "application/pdf", pdf_bytes)
        status_code, resp = self._request(
            "/api/invoices/upload",
            method="POST",
            headers={"Content-Type": ctype},
            body=body,
        )
        self.assertEqual(status_code, 201)
        return str(resp["id"])

    def test_nonexistent_invoice_returns_404(self) -> None:
        status_code, resp = self._request("/api/invoices/missing-id/extract-data", method="POST")
        self.assertEqual(status_code, 404)
        self.assertIn("not found", str(resp["detail"]).lower())

    def test_extraction_before_text_extraction_returns_400(self) -> None:
        invoice_id = self._upload_digital_invoice()
        status_code, resp = self._request(
            f"/api/invoices/{invoice_id}/extract-data",
            method="POST",
        )
        self.assertEqual(status_code, 400)
        self.assertIn("extract text first", str(resp["detail"]).lower())

    def test_valid_digital_invoice_extraction_and_state_persistence(self) -> None:
        invoice_id = self._upload_digital_invoice(
            "Metro Office Supplies\n12 Civic Rd\nTax ID: ABN 123456789\nInvoice #INV-9001\nDate: 2026-11-15\nDue: 2026-12-15\nCurrency: AUD\nPO-774\nSubtotal: 100.00\nGST: 10.00\nTotal: 110.00"
        )
        text_status, _ = self._request(f"/api/invoices/{invoice_id}/extract-text", method="POST")
        self.assertEqual(text_status, 200)

        payload = {
            "vendor_name": "Metro Office Supplies",
            "vendor_address": "12 Civic Rd",
            "vendor_tax_id": "ABN 123456789",
            "invoice_number": "INV-9001",
            "invoice_date": "2026-11-15",
            "due_date": "2026-12-15",
            "currency": "AUD",
            "purchase_order_number": "PO-774",
            "subtotal": "100.00",
            "tax_amount": "10.00",
            "discount_amount": None,
            "shipping_amount": None,
            "grand_total": "110.00",
            "line_items": [
                {
                    "description": "A4 Paper Box",
                    "quantity": "2",
                    "unit_price": "50.00",
                    "tax_rate": "10.0",
                    "amount": "100.00",
                }
            ],
            "evidence": [
                {"field_name": "vendor_name", "snippet": "Metro Office Supplies"},
                {"field_name": "invoice_number", "snippet": "Invoice #INV-9001"},
                {"field_name": "grand_total", "snippet": "Total: 110.00"},
            ],
            "warnings": [],
        }
        self._gemini_behavior = lambda **_kwargs: SimpleNamespace(text=json.dumps(payload))

        status_code, resp = self._request(
            f"/api/invoices/{invoice_id}/extract-data",
            method="POST",
        )
        self.assertEqual(status_code, 200)
        self.assertEqual(resp["invoice_id"], invoice_id)
        self.assertEqual(resp["extraction_status"], "completed")
        self.assertEqual(resp["model_name"], "gemini-3.8-flash")
        self.assertEqual(resp["warnings"], [])
        self.assertEqual(resp["data"]["vendor_name"], "Metro Office Supplies")
        self.assertEqual(resp["data"]["invoice_number"], "INV-9001")
        self.assertEqual(resp["data"]["invoice_date"], "2026-11-15")
        self.assertEqual(resp["data"]["currency"], "AUD")
        self.assertEqual(Decimal(str(resp["data"]["grand_total"])), Decimal("110.00"))
        self.assertEqual(len(resp["data"]["line_items"]), 1)
        self.assertEqual(len(resp["evidence"]), 3)
        self.assertNotIn("fake-test-secret-key-do-not-leak", json.dumps(resp))

        state_status, state_body = self._request(f"/api/invoices/{invoice_id}/extraction-state")
        self.assertEqual(state_status, 200)
        self.assertIsNotNone(state_body["text_extraction"])
        self.assertIsNotNone(state_body["data_extraction"])

    def test_scanned_invoice_text_supported(self) -> None:
        invoice_id = self._upload_digital_invoice("placeholder")
        scanned_text = InvoiceTextExtractionResponse(
            invoice_id=invoice_id,
            extraction_status="completed",
            extraction_method="ocr",
            page_count=1,
            pages=[ExtractedPage(page_number=1, extracted_text="SCAN CO\nINV-44\nTOTAL USD 55.25")],
            combined_text="SCAN CO\nINV-44\nTOTAL USD 55.25",
            warnings=[],
            extracted_at=datetime.now(timezone.utc),
        )
        self.extraction_store.save_text_extraction(scanned_text)

        self._gemini_behavior = lambda **_kwargs: SimpleNamespace(
            text=json.dumps(
                {
                    "vendor_name": "SCAN CO",
                    "invoice_number": "INV-44",
                    "currency": "USD",
                    "grand_total": "55.25",
                    "line_items": [],
                    "evidence": [{"field_name": "grand_total", "snippet": "TOTAL USD 55.25"}],
                    "warnings": [],
                }
            )
        )

        status_code, resp = self._request(
            f"/api/invoices/{invoice_id}/extract-data",
            method="POST",
        )
        self.assertEqual(status_code, 200)
        self.assertEqual(resp["data"]["vendor_name"], "SCAN CO")
        self.assertEqual(resp["data"]["currency"], "USD")
        self.assertEqual(Decimal(str(resp["data"]["grand_total"])), Decimal("55.25"))

    def test_missing_invoice_number_stays_null_with_warning(self) -> None:
        invoice_id = self._upload_digital_invoice("Acme Corp\nTotal: 80.00")
        self._request(f"/api/invoices/{invoice_id}/extract-text", method="POST")

        self._gemini_behavior = lambda **_kwargs: SimpleNamespace(
            text=json.dumps(
                {
                    "vendor_name": "Acme Corp",
                    "invoice_number": None,
                    "grand_total": "80.00",
                    "line_items": [],
                    "evidence": [],
                    "warnings": [],
                }
            )
        )

        status_code, resp = self._request(
            f"/api/invoices/{invoice_id}/extract-data",
            method="POST",
        )
        self.assertEqual(status_code, 200)
        self.assertIsNone(resp["data"]["invoice_number"])
        self.assertEqual(resp["extraction_status"], "completed_with_warnings")
        self.assertTrue(any("invoice number" in w.lower() for w in resp["warnings"]))

    def test_missing_vendor_details_stays_null_with_warning(self) -> None:
        invoice_id = self._upload_digital_invoice("Invoice #INV-12\nTotal: 45.00")
        self._request(f"/api/invoices/{invoice_id}/extract-text", method="POST")

        self._gemini_behavior = lambda **_kwargs: SimpleNamespace(
            text=json.dumps(
                {
                    "vendor_name": None,
                    "vendor_address": None,
                    "vendor_tax_id": None,
                    "invoice_number": "INV-12",
                    "grand_total": "45.00",
                    "line_items": [],
                    "evidence": [],
                    "warnings": [],
                }
            )
        )

        status_code, resp = self._request(
            f"/api/invoices/{invoice_id}/extract-data",
            method="POST",
        )
        self.assertEqual(status_code, 200)
        self.assertIsNone(resp["data"]["vendor_name"])
        self.assertIsNone(resp["data"]["vendor_address"])
        self.assertIsNone(resp["data"]["vendor_tax_id"])
        self.assertEqual(resp["extraction_status"], "completed_with_warnings")
        self.assertTrue(any("vendor name" in w.lower() for w in resp["warnings"]))

    def test_multiple_line_items_decimal_precision(self) -> None:
        invoice_id = self._upload_digital_invoice("Multi Line Invoice #M-100 Total 315.75")
        self._request(f"/api/invoices/{invoice_id}/extract-text", method="POST")

        self._gemini_behavior = lambda **_kwargs: SimpleNamespace(
            text=json.dumps(
                {
                    "vendor_name": "Civic Contractors",
                    "invoice_number": "M-100",
                    "currency": "USD",
                    "subtotal": "287.05",
                    "tax_amount": "28.70",
                    "grand_total": "315.75",
                    "line_items": [
                        {
                            "description": "Road Repair Service",
                            "quantity": "3",
                            "unit_price": "75.50",
                            "tax_rate": "10.00",
                            "amount": "226.50",
                        },
                        {
                            "description": "Safety Cones",
                            "quantity": "5",
                            "unit_price": "12.11",
                            "tax_rate": "10.00",
                            "amount": "60.55",
                        },
                    ],
                    "evidence": [],
                    "warnings": [],
                }
            )
        )

        status_code, resp = self._request(
            f"/api/invoices/{invoice_id}/extract-data",
            method="POST",
        )
        self.assertEqual(status_code, 200)
        items = resp["data"]["line_items"]
        self.assertEqual(len(items), 2)
        self.assertEqual(Decimal(str(items[0]["unit_price"])), Decimal("75.50"))
        self.assertEqual(Decimal(str(items[1]["amount"])), Decimal("60.55"))

    def test_invalid_or_malformed_gemini_response_returns_502(self) -> None:
        invoice_id = self._upload_digital_invoice("Invoice #X-1 Total 10.00")
        self._request(f"/api/invoices/{invoice_id}/extract-text", method="POST")

        # 1. Non-JSON response
        self._gemini_behavior = lambda **_kwargs: SimpleNamespace(text="not-json{{{")
        status_code, resp = self._request(
            f"/api/invoices/{invoice_id}/extract-data",
            method="POST",
        )
        self.assertEqual(status_code, 502)
        self.assertIn("invalid json", str(resp["detail"]).lower())

        # 2. Invalid Decimal inside JSON
        self._gemini_behavior = lambda **_kwargs: SimpleNamespace(
            text=json.dumps({"vendor_name": "Acme", "grand_total": "not-a-decimal"})
        )
        status_code, resp = self._request(
            f"/api/invoices/{invoice_id}/extract-data",
            method="POST",
        )
        self.assertEqual(status_code, 502)
        self.assertIn("expected invoice schema", str(resp["detail"]).lower())

    def test_gemini_api_failure_rate_limit_and_timeout(self) -> None:
        invoice_id = self._upload_digital_invoice("Invoice #X-2 Total 20.00")
        self._request(f"/api/invoices/{invoice_id}/extract-text", method="POST")

        # Rate limit (429)
        def raise_rate_limit(**_kwargs):
            raise genai_errors.ClientError(429, {"error": {"message": "RESOURCE_EXHAUSTED"}})

        self._gemini_behavior = raise_rate_limit
        status_code, resp = self._request(
            f"/api/invoices/{invoice_id}/extract-data",
            method="POST",
        )
        self.assertEqual(status_code, 429)
        self.assertNotIn("fake-test-secret-key-do-not-leak", json.dumps(resp))

        # Generic API failure (502)
        def raise_server_err(**_kwargs):
            raise genai_errors.ServerError(500, {"error": {"message": "Internal backend error"}})

        self._gemini_behavior = raise_server_err
        status_code, _ = self._request(
            f"/api/invoices/{invoice_id}/extract-data",
            method="POST",
        )
        self.assertEqual(status_code, 502)

        # Timeout (504)
        def raise_timeout(**_kwargs):
            raise TimeoutError("Request timed out")

        self._gemini_behavior = raise_timeout
        status_code, _ = self._request(
            f"/api/invoices/{invoice_id}/extract-data",
            method="POST",
        )
        self.assertEqual(status_code, 504)

    def test_missing_api_key_returns_503(self) -> None:
        no_key_settings = Settings(
            upload_dir=str(self.temp_path / "uploads"),
            invoice_metadata_file=str(self.temp_path / "data" / "invoices.json"),
            extractions_dir=str(self.temp_path / "data" / "extractions"),
            gemini_api_key="",
        )
        service = GeminiInvoiceDataService(settings=no_key_settings)
        text_extraction = InvoiceTextExtractionResponse(
            invoice_id="inv-no-key",
            extraction_status="completed",
            extraction_method="pdf_text",
            page_count=1,
            pages=[ExtractedPage(page_number=1, extracted_text="Invoice 1 Total 10")],
            combined_text="Invoice 1 Total 10",
            warnings=[],
            extracted_at=datetime.now(timezone.utc),
        )

        from fastapi import HTTPException

        with self.assertRaises(HTTPException) as ctx:
            service.extract_data("inv-no-key", text_extraction)
        self.assertEqual(ctx.exception.status_code, 503)


if __name__ == "__main__":
    unittest.main()
