from datetime import datetime, timezone
import logging
from pathlib import Path
import shutil

from fastapi import HTTPException, status
from PIL import Image, ImageOps, UnidentifiedImageError
import pymupdf
import pytesseract

from app.core.config import Settings
from app.models.invoice import InvoiceRecord
from app.schemas.invoice import ExtractedPage, InvoiceTextExtractionResponse

IMAGE_FILE_TYPES = {"JPG", "JPEG", "PNG"}
PDF_RENDER_DPI = 200
IMAGE_OCR_OEM = 3
IMAGE_OCR_PSM = 6

logger = logging.getLogger(__name__)


class TextExtractionService:
    """Extracts text from uploaded PDFs (selectable + OCR fallback) and images."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def extract_text(self, record: InvoiceRecord) -> InvoiceTextExtractionResponse:
        file_path = self._resolve_stored_file(record)
        file_type = record.file_type.upper()

        if file_type == "PDF":
            return self._extract_from_pdf(record, file_path)
        if file_type in IMAGE_FILE_TYPES:
            return self._extract_from_image(record, file_path)

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type '{record.file_type}' for text extraction.",
        )

    def _resolve_stored_file(self, record: InvoiceRecord) -> Path:
        upload_dir = self._settings.upload_path.resolve()
        file_path = (upload_dir / record.stored_filename).resolve()

        if file_path.parent != upload_dir or not file_path.is_file():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Stored invoice file could not be found.",
            )

        if file_path.stat().st_size == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The stored invoice file is empty.",
            )

        return file_path

    def _ensure_tesseract_available(self) -> None:
        tesseract_cmd = (self._settings.tesseract_cmd or "").strip()
        if not tesseract_cmd:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Tesseract OCR executable path is not configured.",
            )

        cmd_path = Path(tesseract_cmd)
        if cmd_path.is_file() or shutil.which(tesseract_cmd):
            return

        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                f"Tesseract OCR executable was not found at '{tesseract_cmd}'. "
                "Please verify TESSERACT_CMD configuration."
            ),
        )

    def _run_ocr(
        self,
        image: Image.Image,
        *,
        psm: int | None = None,
        oem: int = IMAGE_OCR_OEM,
    ) -> str:
        self._ensure_tesseract_available()
        pytesseract.pytesseract.tesseract_cmd = self._settings.tesseract_cmd

        config = f"--oem {oem} --psm {psm}" if psm is not None else ""
        mode_label = f"oem={oem}, psm={psm}" if psm is not None else "default (psm=3)"
        logger.info("Running Tesseract OCR with %s", mode_label)

        try:
            raw_text = (
                pytesseract.image_to_string(image, config=config)
                if config
                else pytesseract.image_to_string(image)
            )
        except pytesseract.TesseractNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Tesseract OCR executable was not found or could not be launched.",
            ) from exc
        except (pytesseract.TesseractError, OSError, RuntimeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="OCR processing failed while reading the document.",
            ) from exc

        cleaned_text = raw_text.replace("\r\n", "\n").strip()
        logger.info(
            "Tesseract OCR completed (%s, chars=%d):\n%s",
            mode_label,
            len(cleaned_text),
            cleaned_text,
        )
        return cleaned_text

    def _extract_from_pdf(
        self,
        record: InvoiceRecord,
        file_path: Path,
    ) -> InvoiceTextExtractionResponse:
        try:
            pdf_bytes = file_path.read_bytes()
            doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        except (pymupdf.FileDataError, RuntimeError, ValueError, OSError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Unable to read PDF: the file appears to be corrupted or invalid.",
            ) from exc

        pages: list[ExtractedPage] = []
        warnings: list[str] = []
        used_pdf_text = False
        used_ocr = False

        try:
            if doc.needs_pass:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="This PDF is password-protected and cannot be extracted.",
                )

            try:
                page_count = doc.page_count
            except (pymupdf.FileDataError, RuntimeError, ValueError, OSError) as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Unable to read PDF: the file appears to be corrupted or invalid.",
                ) from exc

            if page_count == 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="The PDF contains no pages.",
                )

            for index in range(page_count):
                page_number = index + 1
                try:
                    page = doc.load_page(index)
                    selectable_text = (page.get_text("text") or "").replace("\r\n", "\n").strip()
                except (pymupdf.FileDataError, RuntimeError, ValueError, OSError) as exc:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Unable to read PDF: the file appears to be corrupted or invalid.",
                    ) from exc

                non_whitespace_count = len("".join(selectable_text.split()))

                if non_whitespace_count >= self._settings.min_pdf_text_chars:
                    used_pdf_text = True
                    page_text = selectable_text
                else:
                    used_ocr = True
                    try:
                        pixmap = page.get_pixmap(dpi=PDF_RENDER_DPI, alpha=False)
                    except (pymupdf.FileDataError, RuntimeError, ValueError, OSError) as exc:
                        raise HTTPException(
                            status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Unable to render PDF page: the file appears to be corrupted or invalid.",
                        ) from exc

                    with Image.frombytes(
                        "RGB", (pixmap.width, pixmap.height), pixmap.samples
                    ) as rendered_image:
                        page_text = self._run_ocr(rendered_image)

                    if not page_text:
                        warnings.append(
                            f"Page {page_number}: no readable text was detected."
                        )

                pages.append(
                    ExtractedPage(
                        page_number=page_number,
                        extracted_text=page_text,
                    )
                )
        finally:
            doc.close()

        if used_pdf_text and used_ocr:
            extraction_method = "mixed"
        elif used_ocr:
            extraction_method = "ocr"
        else:
            extraction_method = "pdf_text"

        combined_text = "\n\n".join(
            page.extracted_text for page in pages if page.extracted_text
        )
        if not combined_text and not warnings:
            warnings.append("No readable text was detected in the PDF.")

        extraction_status = "completed_with_warnings" if warnings else "completed"

        return InvoiceTextExtractionResponse(
            invoice_id=record.id,
            extraction_status=extraction_status,
            extraction_method=extraction_method,
            page_count=len(pages),
            pages=pages,
            combined_text=combined_text,
            warnings=warnings,
            extracted_at=datetime.now(timezone.utc),
        )

    def _extract_from_image(
        self,
        record: InvoiceRecord,
        file_path: Path,
    ) -> InvoiceTextExtractionResponse:
        try:
            with Image.open(file_path) as opened:
                opened.load()
                oriented = ImageOps.exif_transpose(opened)
                rgb_image = oriented.convert("RGB")
        except (UnidentifiedImageError, OSError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Unable to read image: the file appears to be corrupted or invalid.",
            ) from exc

        try:
            extracted_text = self._run_ocr(
                rgb_image,
                oem=IMAGE_OCR_OEM,
                psm=IMAGE_OCR_PSM,
            )
        finally:
            rgb_image.close()

        warnings: list[str] = []
        if not extracted_text:
            warnings.append("No readable text was detected in the image.")

        extraction_status = "completed_with_warnings" if warnings else "completed"

        return InvoiceTextExtractionResponse(
            invoice_id=record.id,
            extraction_status=extraction_status,
            extraction_method="image_ocr",
            page_count=1,
            pages=[ExtractedPage(page_number=1, extracted_text=extracted_text)],
            combined_text=extracted_text,
            warnings=warnings,
            extracted_at=datetime.now(timezone.utc),
        )
