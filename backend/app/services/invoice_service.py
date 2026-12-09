from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import uuid

from fastapi import HTTPException, UploadFile, status

from app.core.config import Settings
from app.models.invoice import InvoiceRecord
from app.schemas.invoice import InvoiceResponse
from app.services.invoice_storage import DuplicateIdempotencyError, InvoiceRepository

UPLOAD_CHUNK_SIZE = 1024 * 1024  # 1 MB
SIGNATURE_READ_BYTES = 16


@dataclass(frozen=True)
class FileFormatSpec:
    """Validation specification for an allowed invoice file format."""

    format_name: str
    canonical_mime: str
    allowed_mimes: frozenset[str]
    signature: bytes


PDF_SPEC = FileFormatSpec(
    format_name="PDF",
    canonical_mime="application/pdf",
    allowed_mimes=frozenset({"application/pdf"}),
    signature=b"%PDF-",
)
JPEG_SPEC = FileFormatSpec(
    format_name="JPEG",
    canonical_mime="image/jpeg",
    allowed_mimes=frozenset({"image/jpeg"}),
    signature=b"\xff\xd8\xff",
)
PNG_SPEC = FileFormatSpec(
    format_name="PNG",
    canonical_mime="image/png",
    allowed_mimes=frozenset({"image/png"}),
    signature=b"\x89PNG\r\n\x1a\n",
)

FORMAT_BY_EXTENSION: dict[str, FileFormatSpec] = {
    ".pdf": PDF_SPEC,
    ".jpg": JPEG_SPEC,
    ".jpeg": JPEG_SPEC,
    ".png": PNG_SPEC,
}

SUPPORTED_FORMATS: tuple[FileFormatSpec, ...] = (PDF_SPEC, JPEG_SPEC, PNG_SPEC)


def _detect_format(header: bytes) -> FileFormatSpec | None:
    """Identify the actual file format from leading magic bytes."""
    for spec in SUPPORTED_FORMATS:
        if header.startswith(spec.signature):
            return spec
    return None


def _to_response(record: InvoiceRecord) -> InvoiceResponse:
    return InvoiceResponse(
        id=record.id,
        original_filename=record.original_filename,
        file_type=record.file_type,
        content_type=record.content_type,
        file_size=record.file_size,
        uploaded_at=record.uploaded_at,
        status=record.status,
        vendor_name=record.vendor_name,
        invoice_number=record.invoice_number,
        invoice_date=record.invoice_date,
        currency=record.currency,
        grand_total=record.grand_total,
        verification_status=record.verification_status,
    )


class InvoiceService:
    """Handles validation, secure storage, and retrieval of uploaded invoices."""

    def __init__(self, settings: Settings, repository: InvoiceRepository) -> None:
        self._settings = settings
        self._repository = repository

    async def upload_invoice(
        self,
        file: UploadFile,
        *,
        idempotency_key: str | None = None,
    ) -> InvoiceResponse:
        cleaned_idempotency_key = (
            idempotency_key.strip()[:128]
            if idempotency_key and idempotency_key.strip()
            else None
        )
        if cleaned_idempotency_key:
            existing = self._repository.get_by_idempotency_key(cleaned_idempotency_key)
            if existing is not None:
                await file.close()
                return _to_response(existing)

        raw_filename = (file.filename or "").strip()
        safe_display_name = Path(raw_filename).name
        if not safe_display_name:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A filename is required.",
            )

        extension = Path(safe_display_name).suffix.lower()
        expected_spec = FORMAT_BY_EXTENSION.get(extension)
        if expected_spec is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Unsupported file extension. Allowed types: PDF, JPG, JPEG, PNG.",
            )

        content_type = (file.content_type or "").split(";")[0].strip().lower()
        if content_type not in expected_spec.allowed_mimes:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Invalid MIME type '{content_type or 'unknown'}' for {extension.upper()} file. "
                    "Allowed types: application/pdf, image/jpeg, image/png."
                ),
            )

        max_bytes = self._settings.max_upload_size_bytes
        chunks: list[bytes] = []
        total_size = 0

        try:
            while True:
                chunk = await file.read(UPLOAD_CHUNK_SIZE)
                if not chunk:
                    break
                total_size += len(chunk)
                if total_size > max_bytes:
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail=f"File exceeds the maximum allowed size of {self._settings.max_upload_size_mb} MB.",
                    )
                chunks.append(chunk)
        finally:
            await file.close()

        if total_size == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded file is empty.",
            )

        file_bytes = b"".join(chunks)
        detected_spec = _detect_format(file_bytes[:SIGNATURE_READ_BYTES])
        if detected_spec is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Unsupported file contents. File signature does not match PDF, JPG, JPEG, or PNG.",
            )

        if detected_spec.format_name != expected_spec.format_name:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"File contents ({detected_spec.format_name}) do not match "
                    f"the '{extension}' file extension."
                ),
            )

        file_sha256 = hashlib.sha256(file_bytes).hexdigest()
        invoice_id = str(uuid.uuid4())
        stored_filename = f"{invoice_id}{extension}"

        upload_dir = self._settings.upload_path.resolve()
        upload_dir.mkdir(parents=True, exist_ok=True)
        target_path = (upload_dir / stored_filename).resolve()
        if target_path.parent != upload_dir:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to resolve safe storage path.",
            )

        try:
            target_path.write_bytes(file_bytes)
            record = InvoiceRecord(
                id=invoice_id,
                original_filename=safe_display_name,
                stored_filename=stored_filename,
                file_type=extension.lstrip(".").upper(),
                content_type=expected_spec.canonical_mime,
                file_size=total_size,
                uploaded_at=datetime.now(timezone.utc),
                status="Uploaded",
                file_sha256=file_sha256,
                idempotency_key=cleaned_idempotency_key,
            )
            self._repository.add(record)
        except DuplicateIdempotencyError as exc:
            target_path.unlink(missing_ok=True)
            return _to_response(exc.existing)
        except OSError as exc:
            target_path.unlink(missing_ok=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to store uploaded invoice.",
            ) from exc
        except Exception:
            target_path.unlink(missing_ok=True)
            raise

        return _to_response(record)

    def list_invoice_records(self) -> list[InvoiceRecord]:
        return self._repository.list_all()

    def list_invoices(
        self,
        *,
        vendor: str | None = None,
        invoice_number: str | None = None,
        verification_status: str | None = None,
    ) -> list[InvoiceResponse]:
        if any(v and v.strip() for v in (vendor, invoice_number, verification_status)):
            records = self._repository.search(
                vendor=vendor,
                invoice_number=invoice_number,
                verification_status=verification_status,
            )
        else:
            records = self._repository.list_all()
        return [_to_response(record) for record in records]

    def get_invoice_record(self, invoice_id: str) -> InvoiceRecord:
        record = self._repository.get_by_id(invoice_id)
        if record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Invoice not found.",
            )
        return record

    def get_invoice(self, invoice_id: str) -> InvoiceResponse:
        return _to_response(self.get_invoice_record(invoice_id))

    def update_status(self, invoice_id: str, new_status: str) -> InvoiceResponse:
        record = self.get_invoice_record(invoice_id)
        updated = replace(record, status=new_status)
        stored = self._repository.update(updated)
        return _to_response(stored)
