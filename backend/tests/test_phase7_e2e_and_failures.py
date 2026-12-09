import io
import json
from pathlib import Path
import shutil
import socket
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
import uuid

from PIL import Image
from sqlalchemy.exc import OperationalError
import uvicorn

from app.api.invoices import get_gemini_extraction_service
from app.core.config import Settings, get_settings
from app.main import create_app
from app.services.gemini_extraction_service import GeminiInvoiceDataService
from app.services.invoice_storage import SqlInvoiceRepository

SAMPLE_DIR = Path(__file__).resolve().parents[1] / "sample_invoices"


def _find_tesseract_cmd() -> str | None:
    which_cmd = shutil.which("tesseract")
    if which_cmd:
        return which_cmd
    for candidate in (
        Path("/opt/homebrew/bin/tesseract"),
        Path("/usr/local/bin/tesseract"),
        Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
    ):
        if candidate.is_file():
            return str(candidate)
    return None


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
    boundary = f"----Phase7Test{uuid.uuid4().hex}"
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


class _StubModels:
    def __init__(self, behavior):
        self._behavior = behavior

    def generate_content(self, **kwargs):
        return self._behavior(**kwargs)


class _StubClient:
    def __init__(self, behavior):
        self.models = _StubModels(behavior)


class Phase7ComprehensiveTests(unittest.TestCase):
    """Comprehensive Phase 7 tests covering failure modes, DB errors, EXIF OCR, and 8 sample invoices."""

    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self._temp_dir.name)
        self.tesseract_cmd = _find_tesseract_cmd() or "tesseract"
        self.test_settings = Settings(
            _env_file=None,
            upload_dir=str(self.temp_path / "uploads"),
            invoice_metadata_file=str(self.temp_path / "data" / "invoices.json"),
            database_url=f"sqlite:///{(self.temp_path / 'data' / 'phase7.db').as_posix()}",
            tesseract_cmd=self.tesseract_cmd,
            gemini_api_key="deterministic-mock-key",
            gemini_model="gemini-2.5-flash",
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
            self.fail("Phase 7 test server failed to start.")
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
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, object] | list[object]]:
        req_headers = {"Accept": "application/json", **(headers or {})}
        body: bytes | None = None
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            req_headers["Content-Type"] = "application/json"
        elif method == "POST":
            body = b""

        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=body,
            method=method,
            headers=req_headers,
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def _upload_bytes(
        self,
        filename: str,
        content_type: str,
        data: bytes,
    ) -> tuple[int, dict[str, object]]:
        body, ctype = _encode_multipart("file", filename, content_type, data)
        req = urllib.request.Request(
            f"{self.base_url}/api/invoices/upload",
            data=body,
            method="POST",
            headers={"Content-Type": ctype},
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def test_database_errors_fail_loudly_without_orphan_files_or_silent_success(self) -> None:
        pdf_bytes = (SAMPLE_DIR / "01_clean_digital_invoice.pdf").read_bytes()

        # 1. Database failure during upload returns 500 JSON, hides DB internals, and removes orphan file
        with patch.object(
            SqlInvoiceRepository,
            "add",
            side_effect=OperationalError("INSERT", {}, Exception("db down secret-dsn")),
        ):
            status_code, body = self._upload_bytes(
                "db-fail.pdf", "application/pdf", pdf_bytes
            )

        self.assertEqual(status_code, 500)
        assert isinstance(body, dict)
        self.assertEqual(body["detail"], "A database error occurred while processing your request.")
        self.assertNotIn("secret-dsn", json.dumps(body))
        uploads_path = self.temp_path / "uploads"
        if uploads_path.exists():
            self.assertEqual(list(uploads_path.iterdir()), [])

        # 2. Database failure during list_invoices returns 500 JSON (never returns [])
        with patch.object(
            SqlInvoiceRepository,
            "list_all",
            side_effect=OperationalError("SELECT", {}, Exception("disk io failure")),
        ):
            list_status, list_body = self._request_json("/api/invoices")
        self.assertEqual(list_status, 500)
        assert isinstance(list_body, dict)
        self.assertEqual(
            list_body["detail"], "A database error occurred while processing your request."
        )

    def test_invalid_ai_payloads_do_not_silently_succeed(self) -> None:
        pdf_bytes = (SAMPLE_DIR / "01_clean_digital_invoice.pdf").read_bytes()
        up_status, up_body = self._upload_bytes("ai-fail.pdf", "application/pdf", pdf_bytes)
        self.assertEqual(up_status, 201)
        inv_id = str(up_body["id"])

        self._request_json(f"/api/invoices/{inv_id}/extract-text", method="POST")

        # 1. Empty Gemini output -> 502
        self._gemini_behavior = lambda **_kwargs: SimpleNamespace(text="   ", parsed=None)
        s1, _ = self._request_json(f"/api/invoices/{inv_id}/extract-data", method="POST")
        self.assertEqual(s1, 502)

        # 2. Invalid date format in AI JSON -> 502
        self._gemini_behavior = lambda **_kwargs: SimpleNamespace(
            text=json.dumps({"vendor_name": "Civic", "invoice_date": "15/10/2026"})
        )
        s2, _ = self._request_json(f"/api/invoices/{inv_id}/extract-data", method="POST")
        self.assertEqual(s2, 502)

        # 3. Verify nothing invalid was persisted into extraction-state
        _, state = self._request_json(f"/api/invoices/{inv_id}/extraction-state")
        assert isinstance(state, dict)
        self.assertIsNone(state["data_extraction"])

    def test_exif_transposed_jpg_is_oriented_before_ocr(self) -> None:
        # Build a tiny valid JPEG with EXIF Orientation = 6 (90 deg CW)
        img = Image.new("RGB", (80, 40), color="white")
        exif = img.getexif()
        exif[274] = 6  # Orientation tag
        buf = io.BytesIO()
        img.save(buf, format="JPEG", exif=exif)
        img.close()

        up_status, up_body = self._upload_bytes(
            "rotated.jpg", "image/jpeg", buf.getvalue()
        )
        self.assertEqual(up_status, 201)
        inv_id = str(up_body["id"])

        captured_sizes: list[tuple[int, int]] = []

        def fake_ocr(pil_img: Image.Image, config: str = "") -> str:
            captured_sizes.append(pil_img.size)
            return "ROTATED RECEIPT OK"

        with patch(
            "app.services.text_extraction_service.TextExtractionService._ensure_tesseract_available"
        ), patch(
            "app.services.text_extraction_service.pytesseract.image_to_string",
            side_effect=fake_ocr,
        ):
            ext_status, _ = self._request_json(
                f"/api/invoices/{inv_id}/extract-text", method="POST"
            )

        self.assertEqual(ext_status, 200)
        # 80x40 with Orientation=6 transposes to 40x80
        self.assertEqual(captured_sizes, [(40, 80)])

    @unittest.skipUnless(
        _find_tesseract_cmd() is not None,
        "Tesseract executable not found on this machine",
    )
    def test_eight_sample_invoices_end_to_end_pipeline(self) -> None:
        samples = [
            (
                "01_clean_digital_invoice.pdf",
                "application/pdf",
                "pdf_text",
                {
                    "vendor_name": "Civic Supplies Pty Ltd",
                    "vendor_address": "100 Council Way, Melbourne",
                    "vendor_tax_id": "ABN 12 345 678 901",
                    "invoice_number": "CS-2026-001",
                    "invoice_date": "2026-10-15",
                    "due_date": "2026-11-15",
                    "currency": "AUD",
                    "purchase_order_number": "PO-401",
                    "subtotal": "200.00",
                    "tax_amount": "20.00",
                    "grand_total": "220.00",
                    "line_items": [
                        {
                            "description": "Office Stationery Pack",
                            "quantity": "4",
                            "unit_price": "50.00",
                            "amount": "200.00",
                        }
                    ],
                    "evidence": [
                        {"field_name": "vendor_name", "snippet": "Civic Supplies Pty Ltd"},
                        {"field_name": "invoice_number", "snippet": "CS-2026-001"},
                        {"field_name": "grand_total", "snippet": "220.00"},
                    ],
                    "warnings": [],
                },
                "Verified",
            ),
            (
                "02_scanned_invoice.pdf",
                "application/pdf",
                "ocr",
                {
                    "vendor_name": "Harbour Maintenance Co",
                    "invoice_number": "HM-2026-044",
                    "invoice_date": "2026-11-02",
                    "due_date": "2026-12-02",
                    "currency": "AUD",
                    "subtotal": "300.00",
                    "tax_amount": "30.00",
                    "grand_total": "330.00",
                    "line_items": [
                        {
                            "description": "Park Bench Repair",
                            "quantity": "1",
                            "unit_price": "300.00",
                            "amount": "300.00",
                        }
                    ],
                    "evidence": [
                        {"field_name": "vendor_name", "snippet": "Harbour Maintenance Co"},
                        {"field_name": "grand_total", "snippet": "330.00"},
                    ],
                    "warnings": [],
                },
                "Verified",
            ),
            (
                "03_jpg_receipt_invoice.jpg",
                "image/jpeg",
                "image_ocr",
                {
                    "vendor_name": "Corner Cafe",
                    "vendor_address": "3 Example Street, Sampleton",
                    "vendor_tax_id": "SPECIMEN-TAX-0003",
                    "invoice_number": "2026-0918-0457",
                    "invoice_date": "2026-09-18",
                    "currency": "INR",
                    "tax_amount": "18.10",
                    "grand_total": "380.00",
                    "line_items": [
                        {"description": "Masala chai", "quantity": "2", "amount": "80.00"},
                        {"description": "Filter coffee", "quantity": "1", "amount": "55.00"},
                        {"description": "Veg sandwich", "quantity": "2", "amount": "180.00"},
                        {"description": "Banana bread", "quantity": "1", "amount": "65.00"},
                    ],
                    "evidence": [
                        {"field_name": "vendor_name", "snippet": "Corner Cafe"},
                        {"field_name": "grand_total", "snippet": "380.00"},
                    ],
                    "warnings": [],
                },
                "Verified",
            ),
            (
                "04_blurry_invoice.jpg",
                "image/jpeg",
                "image_ocr",
                {
                    "vendor_name": None,
                    "invoice_number": None,
                    "grand_total": None,
                    "line_items": [],
                    "evidence": [],
                    "warnings": ["OCR text is blurry and incomplete."],
                },
                "Needs Review",
            ),
            (
                "05_missing_number_invoice.pdf",
                "application/pdf",
                "pdf_text",
                {
                    "vendor_name": "Northside Catering",
                    "vendor_address": "22 Station Rd",
                    "invoice_number": None,
                    "invoice_date": "2026-11-10",
                    "currency": "AUD",
                    "subtotal": "150.00",
                    "tax_amount": "15.00",
                    "grand_total": "165.00",
                    "line_items": [
                        {
                            "description": "Council Workshop Lunch",
                            "quantity": "1",
                            "amount": "150.00",
                        }
                    ],
                    "evidence": [
                        {"field_name": "vendor_name", "snippet": "Northside Catering"},
                        {"field_name": "grand_total", "snippet": "165.00"},
                    ],
                    "warnings": [],
                },
                "Needs Review",
            ),
            (
                "06_incorrect_total_invoice.pdf",
                "application/pdf",
                "pdf_text",
                {
                    "vendor_name": "Metro Electrical Services",
                    "invoice_number": "ME-2026-077",
                    "invoice_date": "2026-11-12",
                    "due_date": "2026-12-12",
                    "currency": "AUD",
                    "subtotal": "100.00",
                    "tax_amount": "10.00",
                    "grand_total": "125.00",
                    "line_items": [
                        {
                            "description": "Streetlight Sensor",
                            "quantity": "1",
                            "unit_price": "100.00",
                            "amount": "100.00",
                        }
                    ],
                    "evidence": [
                        {"field_name": "vendor_name", "snippet": "Metro Electrical Services"},
                        {"field_name": "grand_total", "snippet": "125.00"},
                    ],
                    "warnings": [],
                },
                "Needs Review",
            ),
            (
                "07_duplicate_invoice.pdf",
                "application/pdf",
                "pdf_text",
                {
                    "vendor_name": "Civic Supplies Ltd",
                    "vendor_address": "100 Council Way, Melbourne",
                    "vendor_tax_id": "ABN 12 345 678 901",
                    "invoice_number": "CS-2026-001",
                    "invoice_date": "2026-10-15",
                    "due_date": "2026-11-15",
                    "currency": "AUD",
                    "subtotal": "200.00",
                    "tax_amount": "20.00",
                    "grand_total": "220.00",
                    "line_items": [
                        {
                            "description": "Office Stationery Pack",
                            "quantity": "4",
                            "unit_price": "50.00",
                            "amount": "200.00",
                        }
                    ],
                    "evidence": [
                        {"field_name": "vendor_name", "snippet": "Civic Supplies Ltd"},
                        {"field_name": "invoice_number", "snippet": "CS-2026-001"},
                    ],
                    "warnings": [],
                },
                "Potential Duplicate",
            ),
            (
                "08_multi_line_invoice.pdf",
                "application/pdf",
                "pdf_text",
                {
                    "vendor_name": "Southern Roadworks Ltd",
                    "vendor_address": "88 Industrial Ave",
                    "vendor_tax_id": "ABN 98 765 432 100",
                    "invoice_number": "SR-2026-309",
                    "invoice_date": "2026-11-20",
                    "due_date": "2026-12-20",
                    "currency": "AUD",
                    "subtotal": "500.00",
                    "tax_amount": "50.00",
                    "shipping_amount": "25.00",
                    "discount_amount": "15.00",
                    "grand_total": "560.00",
                    "line_items": [
                        {
                            "description": "Traffic Cones",
                            "quantity": "10",
                            "unit_price": "15.25",
                            "amount": "152.50",
                        },
                        {
                            "description": "Safety Vest",
                            "quantity": "5",
                            "unit_price": "22.10",
                            "amount": "110.50",
                        },
                        {
                            "description": "Line Paint",
                            "quantity": "3",
                            "unit_price": "40.00",
                            "amount": "120.00",
                        },
                        {
                            "description": "Labour Setup",
                            "quantity": "2",
                            "unit_price": "58.50",
                            "amount": "117.00",
                        },
                    ],
                    "evidence": [
                        {"field_name": "vendor_name", "snippet": "Southern Roadworks Ltd"},
                        {"field_name": "grand_total", "snippet": "560.00"},
                    ],
                    "warnings": [],
                },
                "Verified",
            ),
        ]

        for filename, mime, expected_method, ai_payload, expected_ver_status in samples:
            file_bytes = (SAMPLE_DIR / filename).read_bytes()
            up_status, up_body = self._upload_bytes(filename, mime, file_bytes)
            self.assertEqual(up_status, 201, filename)
            inv_id = str(up_body["id"])

            txt_status, txt_body = self._request_json(
                f"/api/invoices/{inv_id}/extract-text", method="POST"
            )
            self.assertEqual(txt_status, 200, filename)
            assert isinstance(txt_body, dict)
            self.assertEqual(txt_body["extraction_method"], expected_method, filename)

            self.assertTrue(str(txt_body["combined_text"]).strip(), filename)
            self._gemini_behavior = (
                lambda p=ai_payload, **_kwargs: SimpleNamespace(text=json.dumps(p))
            )
            data_status, _ = self._request_json(
                f"/api/invoices/{inv_id}/extract-data", method="POST"
            )
            self.assertEqual(data_status, 200, filename)

            ver_status, ver_body = self._request_json(
                f"/api/invoices/{inv_id}/verify", method="POST"
            )
            self.assertEqual(ver_status, 200, filename)
            assert isinstance(ver_body, dict)
            self.assertEqual(
                ver_body["verification_status"], expected_ver_status, filename
            )

            if filename == "04_blurry_invoice.jpg":
                app_status, _ = self._request_json(
                    f"/api/invoices/{inv_id}/approve", method="POST", payload={}
                )
                self.assertEqual(app_status, 400)
                rej_status, rej_body = self._request_json(
                    f"/api/invoices/{inv_id}/reject",
                    method="POST",
                    payload={"reason": "Unreadable blurry photograph; request clearer scan."},
                )
                self.assertEqual(rej_status, 200)
                assert isinstance(rej_body, dict)
                self.assertEqual(rej_body["review"]["review_status"], "Rejected")


if __name__ == "__main__":
    unittest.main()
