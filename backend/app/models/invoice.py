from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal


@dataclass(frozen=True)
class InvoiceRecord:
    """Domain record representing an uploaded invoice stored on the server."""

    id: str
    original_filename: str
    stored_filename: str
    file_type: str
    content_type: str
    file_size: int
    uploaded_at: datetime
    status: str
    file_sha256: str | None = None
    idempotency_key: str | None = None
    vendor_name: str | None = None
    invoice_number: str | None = None
    invoice_date: date | None = None
    currency: str | None = None
    grand_total: Decimal | None = None
    verification_status: str | None = None

    def to_dict(self) -> dict[str, str | int | None]:
        return {
            "id": self.id,
            "original_filename": self.original_filename,
            "stored_filename": self.stored_filename,
            "file_type": self.file_type,
            "content_type": self.content_type,
            "file_size": self.file_size,
            "uploaded_at": self.uploaded_at.isoformat(),
            "status": self.status,
            "file_sha256": self.file_sha256,
            "idempotency_key": self.idempotency_key,
            "vendor_name": self.vendor_name,
            "invoice_number": self.invoice_number,
            "invoice_date": self.invoice_date.isoformat() if self.invoice_date else None,
            "currency": self.currency,
            "grand_total": str(self.grand_total) if self.grand_total is not None else None,
            "verification_status": self.verification_status,
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> "InvoiceRecord":
        raw_inv_date = data.get("invoice_date")
        raw_total = data.get("grand_total")
        return cls(
            id=str(data["id"]),
            original_filename=str(data["original_filename"]),
            stored_filename=str(data["stored_filename"]),
            file_type=str(data["file_type"]),
            content_type=str(data["content_type"]),
            file_size=int(data["file_size"]),  # type: ignore[arg-type]
            uploaded_at=datetime.fromisoformat(str(data["uploaded_at"])),
            status=str(data["status"]),
            file_sha256=str(data["file_sha256"]) if data.get("file_sha256") else None,
            idempotency_key=(
                str(data["idempotency_key"]) if data.get("idempotency_key") else None
            ),
            vendor_name=str(data["vendor_name"]) if data.get("vendor_name") else None,
            invoice_number=(
                str(data["invoice_number"]) if data.get("invoice_number") else None
            ),
            invoice_date=date.fromisoformat(str(raw_inv_date)) if raw_inv_date else None,
            currency=str(data["currency"]) if data.get("currency") else None,
            grand_total=Decimal(str(raw_total)) if raw_total is not None else None,
            verification_status=(
                str(data["verification_status"])
                if data.get("verification_status")
                else None
            ),
        )
