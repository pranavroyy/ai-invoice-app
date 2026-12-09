import io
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
import zipfile

import uvicorn

from app.core.config import Settings, get_settings
from app.main import create_app


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _build_minimal_pptx_bytes() -> bytes:
    """Create a real ZIP-based PPTX payload (PK\\x03\\x04 header)."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types></Types>")
        archive.writestr("ppt/presentation.xml", "<p:presentation/>")
    return buffer.getvalue()


def _encode_multipart(
    field_name: str,
    filename: str,
    content_type: str,
    data: bytes,
) -> tuple[bytes, str]:
    boundary = f"----TestBoundary{uuid.uuid4().hex}"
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


class InvoiceUploadValidationTests(unittest.TestCase):
    """End-to-end HTTP tests for POST /api/invoices/upload validation."""

    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self._temp_dir.name)
        self.uploads_dir = self.temp_path / "uploads"
        self.metadata_file = self.temp_path / "data" / "invoices.json"

        test_settings = Settings(
            _env_file=None,
            upload_dir=str(self.uploads_dir),
            invoice_metadata_file=str(self.metadata_file),
            max_upload_size_mb=10,
        )

        self.app = create_app()
        self.app.dependency_overrides[get_settings] = lambda: test_settings

        self.port = _find_free_port()
        config = uvicorn.Config(
            self.app,
            host="127.0.0.1",
            port=self.port,
            log_level="error",
        )
        self.server = uvicorn.Server(config)
        self.server_thread = threading.Thread(target=self.server.run, daemon=True)
        self.server_thread.start()

        deadline = time.monotonic() + 5.0
        while not self.server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        if not self.server.started:
            self.fail("Test Uvicorn server failed to start within 5 seconds.")

        self.base_url = f"http://127.0.0.1:{self.port}"

    def tearDown(self) -> None:
        self.server.should_exit = True
        self.server_thread.join(timeout=5.0)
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
            data=body,
            method=method,
            headers=headers or {},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def _upload(
        self,
        filename: str,
        content_type: str,
        content: bytes,
    ) -> tuple[int, dict[str, object]]:
        body, header_ctype = _encode_multipart("file", filename, content_type, content)
        return self._request(
            "/api/invoices/upload",
            method="POST",
            headers={"Content-Type": header_ctype},
            body=body,
        )

    def _assert_nothing_stored(self) -> None:
        if self.uploads_dir.exists():
            self.assertEqual(list(self.uploads_dir.iterdir()), [])
        status_code, invoices = self._request("/api/invoices")
        self.assertEqual(status_code, 200)
        self.assertEqual(invoices, [])

    def test_health_endpoint_preserved(self) -> None:
        status_code, body = self._request("/health")
        self.assertEqual(status_code, 200)
        self.assertEqual(body["status"], "ok")

    def test_genuine_pdf_accepted(self) -> None:
        pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF"
        status_code, body = self._upload("invoice-001.pdf", "application/pdf", pdf_bytes)

        self.assertEqual(status_code, 201)
        self.assertEqual(body["original_filename"], "invoice-001.pdf")
        self.assertEqual(body["file_type"], "PDF")
        self.assertEqual(body["content_type"], "application/pdf")
        self.assertEqual(body["file_size"], len(pdf_bytes))
        self.assertEqual(body["status"], "Uploaded")
        self.assertIn("uploaded_at", body)
        uuid.UUID(str(body["id"]))

        stored_file = self.uploads_dir / f"{body['id']}.pdf"
        self.assertTrue(stored_file.exists())
        self.assertEqual(stored_file.read_bytes(), pdf_bytes)

        get_status, fetched = self._request(f"/api/invoices/{body['id']}")
        self.assertEqual(get_status, 200)
        self.assertEqual(fetched["id"], body["id"])

    def test_genuine_png_accepted(self) -> None:
        png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01"
        status_code, body = self._upload("scan.png", "image/png", png_bytes)

        self.assertEqual(status_code, 201)
        self.assertEqual(body["file_type"], "PNG")
        self.assertEqual(body["content_type"], "image/png")
        self.assertEqual(body["status"], "Uploaded")
        self.assertTrue((self.uploads_dir / f"{body['id']}.png").exists())

    def test_genuine_jpeg_accepted(self) -> None:
        jpeg_bytes = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01"
        status_code, body = self._upload("receipt.jpg", "image/jpeg", jpeg_bytes)

        self.assertEqual(status_code, 201)
        self.assertEqual(body["file_type"], "JPG")
        self.assertEqual(body["content_type"], "image/jpeg")
        self.assertEqual(body["status"], "Uploaded")
        self.assertTrue((self.uploads_dir / f"{body['id']}.jpg").exists())

    def test_pptx_renamed_to_pdf_rejected(self) -> None:
        pptx_bytes = _build_minimal_pptx_bytes()
        status_code, body = self._upload(
            "presentation.pdf",
            "application/pdf",
            pptx_bytes,
        )

        self.assertEqual(status_code, 400)
        self.assertIn("detail", body)
        self._assert_nothing_stored()

    def test_txt_renamed_to_pdf_rejected(self) -> None:
        txt_bytes = b"Vendor: Acme Corp\nAmount: 150.00\n"
        status_code, body = self._upload("notes.pdf", "application/pdf", txt_bytes)

        self.assertEqual(status_code, 400)
        self.assertIn("detail", body)
        self._assert_nothing_stored()

    def test_png_renamed_to_jpg_rejected(self) -> None:
        png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
        status_code, body = self._upload("disguised.jpg", "image/jpeg", png_bytes)

        self.assertEqual(status_code, 400)
        self.assertIn("detail", body)
        self._assert_nothing_stored()

    def test_random_binary_file_rejected(self) -> None:
        random_bytes = bytes(range(16, 256))
        status_code, body = self._upload("binary.pdf", "application/pdf", random_bytes)

        self.assertEqual(status_code, 400)
        self.assertIn("detail", body)
        self._assert_nothing_stored()

    def test_empty_file_rejected(self) -> None:
        status_code, body = self._upload("empty.pdf", "application/pdf", b"")

        self.assertEqual(status_code, 400)
        self.assertIn("detail", body)
        self._assert_nothing_stored()

    def test_file_exceeding_10mb_rejected(self) -> None:
        oversized_pdf = b"%PDF-" + (b"0" * (10 * 1024 * 1024))
        status_code, body = self._upload(
            "oversized.pdf",
            "application/pdf",
            oversized_pdf,
        )

        self.assertEqual(status_code, 413)
        self.assertIn("detail", body)
        self._assert_nothing_stored()


if __name__ == "__main__":
    unittest.main()
