import os
from pathlib import Path
from threading import Lock

from app.schemas.invoice import (
    InvoiceDataExtractionResponse,
    InvoiceTextExtractionResponse,
    InvoiceVerificationResponse,
)


class JsonExtractionStore:
    """Stores Phase 2 text extraction and Phase 3 structured data per invoice ID."""

    def __init__(self, extractions_dir: Path) -> None:
        self._dir = extractions_dir.resolve()
        self._lock = Lock()

    def _safe_file_path(self, invoice_id: str, suffix: str) -> Path:
        safe_id = Path(invoice_id).name
        if not safe_id or safe_id != invoice_id or ".." in safe_id:
            raise ValueError("Invalid invoice ID for storage path.")
        target = (self._dir / f"{safe_id}_{suffix}.json").resolve()
        if target.parent != self._dir:
            raise ValueError("Invalid extraction storage path.")
        return target

    def _write_json(self, target: Path, json_text: str) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        temp_path = target.with_suffix(".tmp")
        temp_path.write_text(json_text, encoding="utf-8")
        os.replace(temp_path, target)

    def save_text_extraction(
        self,
        result: InvoiceTextExtractionResponse,
    ) -> InvoiceTextExtractionResponse:
        target = self._safe_file_path(result.invoice_id, "text")
        with self._lock:
            self._write_json(target, result.model_dump_json(indent=2))
        return result

    def get_text_extraction(
        self,
        invoice_id: str,
    ) -> InvoiceTextExtractionResponse | None:
        target = self._safe_file_path(invoice_id, "text")
        with self._lock:
            if not target.is_file():
                return None
            raw = target.read_text(encoding="utf-8")
        return InvoiceTextExtractionResponse.model_validate_json(raw)

    def save_data_extraction(
        self,
        result: InvoiceDataExtractionResponse,
    ) -> InvoiceDataExtractionResponse:
        target = self._safe_file_path(result.invoice_id, "data")
        with self._lock:
            self._write_json(target, result.model_dump_json(indent=2))
        return result

    def get_data_extraction(
        self,
        invoice_id: str,
    ) -> InvoiceDataExtractionResponse | None:
        target = self._safe_file_path(invoice_id, "data")
        with self._lock:
            if not target.is_file():
                return None
            raw = target.read_text(encoding="utf-8")
        return InvoiceDataExtractionResponse.model_validate_json(raw)

    def save_verification(
        self,
        result: InvoiceVerificationResponse,
    ) -> InvoiceVerificationResponse:
        target = self._safe_file_path(result.invoice_id, "verification")
        with self._lock:
            self._write_json(target, result.model_dump_json(indent=2))
        return result

    def get_verification(
        self,
        invoice_id: str,
    ) -> InvoiceVerificationResponse | None:
        target = self._safe_file_path(invoice_id, "verification")
        with self._lock:
            if not target.is_file():
                return None
            raw = target.read_text(encoding="utf-8")
        return InvoiceVerificationResponse.model_validate_json(raw)
