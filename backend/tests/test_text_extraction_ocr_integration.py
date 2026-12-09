import io
import json
from pathlib import Path
import shutil
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import uuid

from PIL import Image, ImageDraw, ImageFont
import pymupdf
import uvicorn

from app.core.config import Settings, get_settings
from app.main import create_app


def _find_tesseract_exe() -> Path | None:
    which_path = shutil.which("tesseract")
    if which_path:
        return Path(which_path)
    for candidate in (
        Path("/opt/homebrew/bin/tesseract"),
        Path("/usr/local/bin/tesseract"),
        Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
    ):
        if candidate.is_file():
            return candidate
    return None


TESSERACT_EXE = _find_tesseract_exe()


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
    boundary = f"----OcrTest{uuid.uuid4().hex}"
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


def _render_text_image_bytes(text: str, fmt: str) -> bytes:
    img = Image.new("RGB", (700, 180), color="white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=36)
    draw.text((30, 60), text, fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    img.close()
    return buf.getvalue()


def _render_scanned_pdf_bytes(text: str) -> bytes:
    img_bytes = _render_text_image_bytes(text, "PNG")
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(pymupdf.Rect(40, 60, 560, 200), stream=img_bytes)
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def _render_digital_multipage_pdf_bytes() -> bytes:
    doc = pymupdf.open()
    for page_num in (1, 2):
        page = doc.new_page()
        page.insert_text(
            (72, 72),
            f"City Council Digital Invoice Page {page_num}",
            fontsize=14,
        )
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


@unittest.skipUnless(
    TESSERACT_EXE is not None and TESSERACT_EXE.is_file(),
    "Tesseract executable not found on this machine",
)
class TextExtractionRealOcrIntegrationTests(unittest.TestCase):
    """Live HTTP integration tests exercising PyMuPDF and real Tesseract OCR."""

    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self._temp_dir.name)
        test_settings = Settings(
            _env_file=None,
            upload_dir=str(self.temp_path / "uploads"),
            invoice_metadata_file=str(self.temp_path / "data" / "invoices.json"),
            tesseract_cmd=str(TESSERACT_EXE),
        )
        self.app = create_app()
        self.app.dependency_overrides[get_settings] = lambda: test_settings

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

    def _post_json(
        self,
        path: str,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
    ) -> tuple[int, dict[str, object]]:
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=body if body is not None else b"",
            method="POST",
            headers=headers or {},
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def _upload_and_extract(
        self,
        filename: str,
        mime: str,
        data: bytes,
    ) -> tuple[int, dict[str, object]]:
        body, ctype = _encode_multipart("file", filename, mime, data)
        up_status, uploaded = self._post_json(
            "/api/invoices/upload",
            headers={"Content-Type": ctype},
            body=body,
        )
        self.assertEqual(up_status, 201, f"Upload failed: {uploaded}")
        return self._post_json(f"/api/invoices/{uploaded['id']}/extract-text")

    def test_real_ocr_png_invoice(self) -> None:
        png_bytes = _render_text_image_bytes("INVOICE 2026 TOTAL 150", "PNG")
        status_code, data = self._upload_and_extract("invoice.png", "image/png", png_bytes)

        self.assertEqual(status_code, 200)
        self.assertEqual(data["extraction_method"], "image_ocr")
        self.assertEqual(data["page_count"], 1)
        self.assertIn("INVOICE", str(data["combined_text"]).upper())
        self.assertIn("150", str(data["combined_text"]))

    def test_real_ocr_jpg_invoice(self) -> None:
        jpg_bytes = _render_text_image_bytes("RECEIPT 908 PAID", "JPEG")
        status_code, data = self._upload_and_extract("receipt.jpg", "image/jpeg", jpg_bytes)

        self.assertEqual(status_code, 200)
        self.assertEqual(data["extraction_method"], "image_ocr")
        self.assertIn("RECEIPT", str(data["combined_text"]).upper())

    def test_real_ocr_scanned_pdf(self) -> None:
        pdf_bytes = _render_scanned_pdf_bytes("SCANNED INV 774")
        status_code, data = self._upload_and_extract("scanned.pdf", "application/pdf", pdf_bytes)

        self.assertEqual(status_code, 200)
        self.assertEqual(data["extraction_method"], "ocr")
        self.assertEqual(data["page_count"], 1)
        self.assertIn("774", str(data["combined_text"]))

    def test_real_digital_multipage_pdf(self) -> None:
        pdf_bytes = _render_digital_multipage_pdf_bytes()
        status_code, data = self._upload_and_extract("digital.pdf", "application/pdf", pdf_bytes)

        self.assertEqual(status_code, 200)
        self.assertEqual(data["extraction_method"], "pdf_text")
        self.assertEqual(data["page_count"], 2)
        self.assertEqual(data["extraction_status"], "completed")

    def test_real_blank_image_returns_warning(self) -> None:
        blank_img = Image.new("RGB", (200, 100), color="white")
        buf = io.BytesIO()
        blank_img.save(buf, format="PNG")
        blank_img.close()

        status_code, data = self._upload_and_extract("blank.png", "image/png", buf.getvalue())
        self.assertEqual(status_code, 200)
        self.assertEqual(data["extraction_status"], "completed_with_warnings")
        self.assertEqual(data["combined_text"], "")
        self.assertTrue(len(data["warnings"]) >= 1)

    def test_nonexistent_invoice_returns_404(self) -> None:
        status_code, data = self._post_json("/api/invoices/does-not-exist/extract-text")
        self.assertEqual(status_code, 404)
        self.assertIn("detail", data)


if __name__ == "__main__":
    unittest.main()
