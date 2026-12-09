from dataclasses import dataclass
from datetime import datetime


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

    def to_dict(self) -> dict[str, str | int]:
        return {
            "id": self.id,
            "original_filename": self.original_filename,
            "stored_filename": self.stored_filename,
            "file_type": self.file_type,
            "content_type": self.content_type,
            "file_size": self.file_size,
            "uploaded_at": self.uploaded_at.isoformat(),
            "status": self.status,
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> "InvoiceRecord":
        return cls(
            id=str(data["id"]),
            original_filename=str(data["original_filename"]),
            stored_filename=str(data["stored_filename"]),
            file_type=str(data["file_type"]),
            content_type=str(data["content_type"]),
            file_size=int(data["file_size"]),  # type: ignore[arg-type]
            uploaded_at=datetime.fromisoformat(str(data["uploaded_at"])),
            status=str(data["status"]),
        )
