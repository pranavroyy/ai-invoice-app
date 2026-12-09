from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
from threading import Lock
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.db.models import InvoiceORM
from app.db.session import session_scope
from app.models.invoice import InvoiceRecord


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _clean_decimal(value: Decimal | None, min_places: int = 0) -> Decimal | None:
    if value is None:
        return None
    text = format(value.normalize(), "f")
    if min_places > 0:
        if "." not in text:
            text = f"{text}.{'0' * min_places}"
        else:
            whole, frac = text.split(".", 1)
            if len(frac) < min_places:
                text = f"{whole}.{frac.ljust(min_places, '0')}"
    return Decimal(text)


class DuplicateIdempotencyError(Exception):
    """Raised when an insert hits a concurrent idempotency_key conflict."""

    def __init__(self, existing: InvoiceRecord) -> None:
        super().__init__("Duplicate idempotency key.")
        self.existing = existing


class InvoiceRepository(Protocol):
    """Persistence interface for invoice metadata."""

    def list_all(self) -> list[InvoiceRecord]:
        """Return all invoices ordered newest first."""
        ...

    def search(
        self,
        *,
        vendor: str | None = None,
        invoice_number: str | None = None,
        verification_status: str | None = None,
    ) -> list[InvoiceRecord]:
        """Return invoices matching optional search and status filters, newest first."""
        ...

    def get_by_id(self, invoice_id: str) -> InvoiceRecord | None:
        """Return a single invoice by ID, or None if not found."""
        ...

    def get_by_idempotency_key(self, idempotency_key: str) -> InvoiceRecord | None:
        """Return an existing invoice for an upload retry idempotency key, if present."""
        ...

    def add(self, record: InvoiceRecord) -> InvoiceRecord:
        """Persist a new invoice record."""
        ...

    def update(self, record: InvoiceRecord) -> InvoiceRecord:
        """Persist changes to an existing invoice record."""
        ...


class JsonInvoiceRepository:
    """Thread-safe JSON file repository retained for isolated unit tests."""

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

    def search(
        self,
        *,
        vendor: str | None = None,
        invoice_number: str | None = None,
        verification_status: str | None = None,
    ) -> list[InvoiceRecord]:
        records = self.list_all()
        vendor_q = (vendor or "").strip().lower()
        inv_q = (invoice_number or "").strip().lower()
        ver_q = (verification_status or "").strip()

        filtered: list[InvoiceRecord] = []
        for rec in records:
            if vendor_q and vendor_q not in (rec.vendor_name or "").lower():
                continue
            if inv_q and inv_q not in (rec.invoice_number or "").lower():
                continue
            if ver_q:
                if ver_q == "Unverified":
                    if rec.verification_status is not None:
                        continue
                elif rec.verification_status != ver_q:
                    continue
            filtered.append(rec)
        return filtered

    def get_by_id(self, invoice_id: str) -> InvoiceRecord | None:
        with self._lock:
            records = self._read_records()
        for record in records:
            if record.id == invoice_id:
                return record
        return None

    def get_by_idempotency_key(self, idempotency_key: str) -> InvoiceRecord | None:
        with self._lock:
            records = self._read_records()
        for record in records:
            if record.idempotency_key == idempotency_key:
                return record
        return None

    def add(self, record: InvoiceRecord) -> InvoiceRecord:
        with self._lock:
            records = self._read_records()
            if record.idempotency_key:
                for existing in records:
                    if existing.idempotency_key == record.idempotency_key:
                        raise DuplicateIdempotencyError(existing)
            records.append(record)
            self._write_records(records)
        return record

    def update(self, record: InvoiceRecord) -> InvoiceRecord:
        with self._lock:
            records = self._read_records()
            replaced = False
            updated_records: list[InvoiceRecord] = []
            for existing in records:
                if existing.id == record.id:
                    updated_records.append(record)
                    replaced = True
                else:
                    updated_records.append(existing)
            if not replaced:
                raise KeyError(f"Invoice '{record.id}' not found in repository.")
            self._write_records(updated_records)
        return record


class SqlInvoiceRepository:
    """SQLAlchemy-backed repository persisting invoices in SQLite or PostgreSQL."""

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url

    @staticmethod
    def _to_record(row: InvoiceORM) -> InvoiceRecord:
        return InvoiceRecord(
            id=row.id,
            original_filename=row.original_filename,
            stored_filename=row.stored_file_path,
            file_type=row.file_type,
            content_type=row.content_type,
            file_size=row.file_size,
            uploaded_at=_ensure_utc(row.upload_timestamp),
            status=row.processing_status,
            file_sha256=row.file_sha256,
            idempotency_key=row.idempotency_key,
            vendor_name=row.vendor_name,
            invoice_number=row.invoice_number,
            invoice_date=row.invoice_date,
            currency=row.currency,
            grand_total=_clean_decimal(row.grand_total, min_places=2),
            verification_status=row.verification_status,
        )

    def list_all(self) -> list[InvoiceRecord]:
        with session_scope(self._database_url) as session:
            stmt = select(InvoiceORM).order_by(InvoiceORM.upload_timestamp.desc())
            rows = session.scalars(stmt).all()
            return [self._to_record(row) for row in rows]

    def search(
        self,
        *,
        vendor: str | None = None,
        invoice_number: str | None = None,
        verification_status: str | None = None,
    ) -> list[InvoiceRecord]:
        with session_scope(self._database_url) as session:
            stmt = select(InvoiceORM)
            vendor_q = (vendor or "").strip().lower()
            inv_q = (invoice_number or "").strip().lower()
            ver_q = (verification_status or "").strip()

            if vendor_q:
                stmt = stmt.where(
                    InvoiceORM.vendor_name.is_not(None),
                    func.lower(InvoiceORM.vendor_name).contains(vendor_q, autoescape=True),
                )
            if inv_q:
                stmt = stmt.where(
                    InvoiceORM.invoice_number.is_not(None),
                    func.lower(InvoiceORM.invoice_number).contains(inv_q, autoescape=True),
                )
            if ver_q:
                if ver_q == "Unverified":
                    stmt = stmt.where(InvoiceORM.verification_status.is_(None))
                else:
                    stmt = stmt.where(InvoiceORM.verification_status == ver_q)

            stmt = stmt.order_by(InvoiceORM.upload_timestamp.desc())
            rows = session.scalars(stmt).all()
            return [self._to_record(row) for row in rows]

    def get_by_id(self, invoice_id: str) -> InvoiceRecord | None:
        with session_scope(self._database_url) as session:
            row = session.get(InvoiceORM, invoice_id)
            return self._to_record(row) if row is not None else None

    def get_by_idempotency_key(self, idempotency_key: str) -> InvoiceRecord | None:
        with session_scope(self._database_url) as session:
            stmt = select(InvoiceORM).where(InvoiceORM.idempotency_key == idempotency_key)
            row = session.scalar(stmt)
            return self._to_record(row) if row is not None else None

    def add(self, record: InvoiceRecord) -> InvoiceRecord:
        try:
            with session_scope(self._database_url) as session:
                row = InvoiceORM(
                    id=record.id,
                    original_filename=record.original_filename,
                    stored_file_path=record.stored_filename,
                    file_type=record.file_type,
                    content_type=record.content_type,
                    file_size=record.file_size,
                    file_sha256=record.file_sha256,
                    idempotency_key=record.idempotency_key,
                    upload_timestamp=record.uploaded_at,
                    processing_status=record.status,
                    vendor_name=record.vendor_name,
                    invoice_number=record.invoice_number,
                    invoice_date=record.invoice_date,
                    currency=record.currency,
                    grand_total=record.grand_total,
                    verification_status=record.verification_status,
                )
                session.add(row)
                session.flush()
                return self._to_record(row)
        except IntegrityError as exc:
            if record.idempotency_key:
                existing = self.get_by_idempotency_key(record.idempotency_key)
                if existing is not None:
                    raise DuplicateIdempotencyError(existing) from exc
            raise

    def update(self, record: InvoiceRecord) -> InvoiceRecord:
        with session_scope(self._database_url) as session:
            row = session.get(InvoiceORM, record.id)
            if row is None:
                raise KeyError(f"Invoice '{record.id}' not found in repository.")
            row.processing_status = record.status
            session.flush()
            return self._to_record(row)
