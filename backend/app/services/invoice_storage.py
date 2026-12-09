import json
import os
from pathlib import Path
from threading import Lock
from typing import Protocol

from app.models.invoice import InvoiceRecord


class InvoiceRepository(Protocol):
    """Persistence interface for invoice metadata (replaceable with a database)."""

    def list_all(self) -> list[InvoiceRecord]:
        """Return all invoices ordered newest first."""
        ...

    def get_by_id(self, invoice_id: str) -> InvoiceRecord | None:
        """Return a single invoice by ID, or None if not found."""
        ...

    def add(self, record: InvoiceRecord) -> InvoiceRecord:
        """Persist a new invoice record."""
        ...


class JsonInvoiceRepository:
    """Thread-safe JSON file repository for temporary invoice metadata storage."""

    def __init__(self, metadata_path: Path) -> None:
        self._metadata_path = metadata_path
        self._lock = Lock()

    def _read_records(self) -> list[InvoiceRecord]:
        if not self._metadata_path.exists():
            return []

        raw_text = self._metadata_path.read_text(encoding="utf-8").strip()
        if not raw_text:
            return []

        payload = json.loads(raw_text)
        if not isinstance(payload, list):
            return []

        return [InvoiceRecord.from_dict(item) for item in payload]

    def _write_records(self, records: list[InvoiceRecord]) -> None:
        self._metadata_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self._metadata_path.with_suffix(".tmp")
        serialized = json.dumps(
            [record.to_dict() for record in records],
            indent=2,
        )
        temp_path.write_text(serialized, encoding="utf-8")
        os.replace(temp_path, self._metadata_path)

    def list_all(self) -> list[InvoiceRecord]:
        with self._lock:
            records = self._read_records()
        return sorted(records, key=lambda record: record.uploaded_at, reverse=True)

    def get_by_id(self, invoice_id: str) -> InvoiceRecord | None:
        with self._lock:
            records = self._read_records()
        for record in records:
            if record.id == invoice_id:
                return record
        return None

    def add(self, record: InvoiceRecord) -> InvoiceRecord:
        with self._lock:
            records = self._read_records()
            records.append(record)
            self._write_records(records)
        return record
