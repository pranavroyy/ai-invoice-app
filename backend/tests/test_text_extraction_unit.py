from datetime import datetime, timezone
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from PIL import Image
import pymupdf
import pytesseract

from app.core.config import Settings
from app.models.invoice import InvoiceRecord
from app.services.invoice_service import InvoiceService
from app.services.invoice_storage import JsonInvoiceRepository
from app.services.text_extraction_service import TextExtractionService


def _make_digital_pdf(path: Path, page_texts: list[str]) -> None:
    doc = pymupdf.open()
    for text in page_texts:
        page = doc.new_page()
        if text:
            page.insert_text((72, 72), text, fontsize=14)
    doc.save(path)
    doc.close()


def _make_scanned_pdf(path: Path, include_digital_first_page: bool = False) -> None:
    doc = pymupdf.open()
    if include_digital_first_page:
        page1 = doc.new_page()
        page1.insert_text((72, 72), "Digital Invoice Header Page One", fontsize=14)

    img = Image.new("RGB", (400, 120), color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    img.close()

    img_page = doc.new_page()
    img_page.insert_image(pymupdf.Rect(50, 50, 350, 170), stream=buf.getvalue())
    doc.save(path)
    doc.close()


def _make_password_pdf(path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Protected Invoice Content", fontsize=14)
    doc.save(
        path,
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        user_pw="secret",
        owner_pw="owner-secret",
    )
    doc.close()


def _make_image(path: Path, fmt: str) -> None:
    img = Image.new("RGB", (300, 100), color="white")
    img.save(path, format=fmt)
    img.close()


class TextExtractionUnitTests(unittest.TestCase):
    """Unit tests for TextExtractionService with mocked Tesseract OCR."""

    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self._temp_dir.name)
        self.uploads_dir = self.temp_path / "uploads"
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.metadata_file = self.temp_path / "data" / "invoices.json"
        self.fake_tesseract = self.temp_path / "tesseract.exe"
        self.fake_tesseract.write_text("stub", encoding="utf-8")

        self.settings = Settings(
            upload_dir=str(self.uploads_dir),
            invoice_metadata_file=str(self.metadata_file),
            tesseract_cmd=str(self.fake_tesseract),
            min_pdf_text_chars=10,
        )
        self.repository = JsonInvoiceRepository(self.metadata_file)
        self.invoice_service = InvoiceService(self.settings, self.repository)
        self.extraction_service = TextExtractionService(self.settings)

    def tearDown(self) -> None:
        self._temp_dir.cleanup()

    def _register_file(
        self,
        invoice_id: str,
        stored_filename: str,
        file_type: str,
        content_type: str,
    ) -> InvoiceRecord:
        file_path = self.uploads_dir / stored_filename
        record = InvoiceRecord(
            id=invoice_id,
            original_filename=stored_filename,
            stored_filename=stored_filename,
            file_type=file_type,
            content_type=content_type,
            file_size=file_path.stat().st_size,
            uploaded_at=datetime.now(timezone.utc),
            status="Uploaded",
        )
        self.repository.add(record)
        return record

    def test_digital_pdf_uses_pdf_text_without_ocr(self) -> None:
        pdf_path = self.uploads_dir / "inv-1.pdf"
        _make_digital_pdf(pdf_path, ["City Council Invoice #1001 Total $250.00"])
        record = self._register_file("inv-1", "inv-1.pdf", "PDF", "application/pdf")

        with patch("app.services.text_extraction_service.pytesseract.image_to_string") as mock_ocr:
            result = self.extraction_service.extract_text(record)

        mock_ocr.assert_not_called()
        self.assertEqual(result.invoice_id, "inv-1")
        self.assertEqual(result.extraction_status, "completed")
        self.assertEqual(result.extraction_method, "pdf_text")
        self.assertEqual(result.page_count, 1)
        self.assertEqual(result.pages[0].page_number, 1)
        self.assertIn("Invoice #1001", result.pages[0].extracted_text)
        self.assertEqual(result.warnings, [])

    def test_multipage_digital_pdf_retains_page_numbers(self) -> None:
        pdf_path = self.uploads_dir / "inv-multi.pdf"
        _make_digital_pdf(
            pdf_path,
            [
                "Page One: Supplier ABC",
                "Page Two: Line Items Breakdown",
                "Page Three: Total Due 420.00",
            ],
        )
        record = self._register_file("inv-multi", "inv-multi.pdf", "PDF", "application/pdf")

        with patch("app.services.text_extraction_service.pytesseract.image_to_string") as mock_ocr:
            result = self.extraction_service.extract_text(record)

        mock_ocr.assert_not_called()
        self.assertEqual(result.extraction_method, "pdf_text")
        self.assertEqual(result.page_count, 3)
        self.assertEqual([p.page_number for p in result.pages], [1, 2, 3])
        self.assertIn("Supplier ABC", result.pages[0].extracted_text)
        self.assertIn("Line Items Breakdown", result.pages[1].extracted_text)
        self.assertIn("Total Due 420.00", result.pages[2].extracted_text)

    def test_scanned_pdf_falls_back_to_ocr(self) -> None:
        pdf_path = self.uploads_dir / "inv-scan.pdf"
        _make_scanned_pdf(pdf_path, include_digital_first_page=False)
        record = self._register_file("inv-scan", "inv-scan.pdf", "PDF", "application/pdf")

        with patch(
            "app.services.text_extraction_service.pytesseract.image_to_string",
            return_value="Scanned Invoice OCR Text",
        ) as mock_ocr:
            result = self.extraction_service.extract_text(record)

        mock_ocr.assert_called_once()
        self.assertEqual(result.extraction_method, "ocr")
        self.assertEqual(result.extraction_status, "completed")
        self.assertEqual(result.page_count, 1)
        self.assertEqual(result.combined_text, "Scanned Invoice OCR Text")

    def test_mixed_pdf_ocrs_only_scanned_pages(self) -> None:
        pdf_path = self.uploads_dir / "inv-mixed.pdf"
        _make_scanned_pdf(pdf_path, include_digital_first_page=True)
        record = self._register_file("inv-mixed", "inv-mixed.pdf", "PDF", "application/pdf")

        with patch(
            "app.services.text_extraction_service.pytesseract.image_to_string",
            return_value="Page Two Scanned Totals",
        ) as mock_ocr:
            result = self.extraction_service.extract_text(record)

        mock_ocr.assert_called_once()
        self.assertEqual(result.extraction_method, "mixed")
        self.assertEqual(result.page_count, 2)
        self.assertIn("Digital Invoice Header Page One", result.pages[0].extracted_text)
        self.assertEqual(result.pages[1].extracted_text, "Page Two Scanned Totals")

    def test_jpg_and_png_image_ocr(self) -> None:
        for idx, (ext, fmt, ftype, mime) in enumerate(
            [
                (".jpg", "JPEG", "JPG", "image/jpeg"),
                (".png", "PNG", "PNG", "image/png"),
            ],
            start=1,
        ):
            img_path = self.uploads_dir / f"img-{idx}{ext}"
            _make_image(img_path, fmt)
            record = self._register_file(f"img-{idx}", f"img-{idx}{ext}", ftype, mime)

            with patch(
                "app.services.text_extraction_service.pytesseract.image_to_string",
                return_value=f"OCR text for {ftype}",
            ) as mock_ocr:
                with self.assertLogs(
                    "app.services.text_extraction_service", level="INFO"
                ) as log_ctx:
                    result = self.extraction_service.extract_text(record)

            mock_ocr.assert_called_once()
            _, kwargs = mock_ocr.call_args
            self.assertEqual(kwargs.get("config"), "--oem 3 --psm 6")
            joined_logs = "\n".join(log_ctx.output)
            self.assertIn("psm=6", joined_logs)
            self.assertIn(f"OCR text for {ftype}", joined_logs)
            self.assertEqual(result.extraction_method, "image_ocr")
            self.assertEqual(result.page_count, 1)
            self.assertEqual(result.combined_text, f"OCR text for {ftype}")
            self.assertEqual(result.warnings, [])

    def test_image_without_readable_text_returns_warning(self) -> None:
        img_path = self.uploads_dir / "blank.png"
        _make_image(img_path, "PNG")
        record = self._register_file("blank-img", "blank.png", "PNG", "image/png")

        with patch(
            "app.services.text_extraction_service.pytesseract.image_to_string",
            return_value="   \n ",
        ):
            result = self.extraction_service.extract_text(record)

        self.assertEqual(result.extraction_status, "completed_with_warnings")
        self.assertEqual(result.extraction_method, "image_ocr")
        self.assertEqual(result.combined_text, "")
        self.assertTrue(len(result.warnings) >= 1)

    def test_empty_pdf_file_rejected(self) -> None:
        empty_path = self.uploads_dir / "empty.pdf"
        empty_path.write_bytes(b"")
        record = self._register_file("empty-pdf", "empty.pdf", "PDF", "application/pdf")

        with self.assertRaises(HTTPException) as ctx:
            self.extraction_service.extract_text(record)
        self.assertEqual(ctx.exception.status_code, 400)

    def test_blank_pdf_page_returns_warning(self) -> None:
        blank_pdf = self.uploads_dir / "blank-page.pdf"
        _make_digital_pdf(blank_pdf, [""])
        record = self._register_file("blank-pdf", "blank-page.pdf", "PDF", "application/pdf")

        with patch(
            "app.services.text_extraction_service.pytesseract.image_to_string",
            return_value="",
        ):
            result = self.extraction_service.extract_text(record)

        self.assertEqual(result.extraction_status, "completed_with_warnings")
        self.assertEqual(result.combined_text, "")
        self.assertIn("Page 1: no readable text was detected.", result.warnings)

    def test_corrupted_pdf_returns_400(self) -> None:
        corrupt_path = self.uploads_dir / "corrupt.pdf"
        corrupt_path.write_bytes(b"%PDF-1.4\nnot-a-valid-xref-structure")
        record = self._register_file("corrupt-pdf", "corrupt.pdf", "PDF", "application/pdf")

        with self.assertRaises(HTTPException) as ctx:
            self.extraction_service.extract_text(record)
        self.assertEqual(ctx.exception.status_code, 400)

    def test_password_protected_pdf_returns_400(self) -> None:
        locked_path = self.uploads_dir / "locked.pdf"
        _make_password_pdf(locked_path)
        record = self._register_file("locked-pdf", "locked.pdf", "PDF", "application/pdf")

        with self.assertRaises(HTTPException) as ctx:
            self.extraction_service.extract_text(record)
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("password-protected", ctx.exception.detail.lower())

    def test_missing_tesseract_executable_returns_503(self) -> None:
        img_path = self.uploads_dir / "img-missing.png"
        _make_image(img_path, "PNG")
        record = self._register_file("img-missing", "img-missing.png", "PNG", "image/png")

        missing_settings = Settings(
            upload_dir=str(self.uploads_dir),
            invoice_metadata_file=str(self.metadata_file),
            tesseract_cmd=str(self.temp_path / "does-not-exist" / "tesseract.exe"),
        )
        service = TextExtractionService(missing_settings)

        with self.assertRaises(HTTPException) as ctx:
            service.extract_text(record)
        self.assertEqual(ctx.exception.status_code, 503)

    def test_ocr_failure_returns_502(self) -> None:
        img_path = self.uploads_dir / "img-fail.png"
        _make_image(img_path, "PNG")
        record = self._register_file("img-fail", "img-fail.png", "PNG", "image/png")

        with patch(
            "app.services.text_extraction_service.pytesseract.image_to_string",
            side_effect=pytesseract.TesseractError(1, "boom"),
        ):
            with self.assertRaises(HTTPException) as ctx:
                self.extraction_service.extract_text(record)
        self.assertEqual(ctx.exception.status_code, 502)

    def test_nonexistent_invoice_id_returns_404(self) -> None:
        with self.assertRaises(HTTPException) as ctx:
            self.invoice_service.get_invoice_record("missing-id")
        self.assertEqual(ctx.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
