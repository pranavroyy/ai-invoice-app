from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
from threading import Lock

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.db.models import (
    InvoiceORM,
    LineItemORM,
    ReviewHistoryORM,
    VerificationResultORM,
)
from app.db.session import session_scope
from app.schemas.invoice import (
    DuplicateMatch,
    DuplicateResolutionRecord,
    FieldEvidence,
    InvoiceDataExtractionResponse,
    InvoiceExtractedData,
    InvoiceLineItem,
    InvoiceReviewResponse,
    InvoiceTextExtractionResponse,
    InvoiceVerificationResponse,
    ReviewHistoryEntry,
    VerificationCheckResult,
)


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


class JsonExtractionStore:
    """JSON file store retained for isolated unit tests."""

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

    def save_review(
        self,
        result: InvoiceReviewResponse,
    ) -> InvoiceReviewResponse:
        target = self._safe_file_path(result.invoice_id, "review")
        with self._lock:
            self._write_json(target, result.model_dump_json(indent=2))
        return result

    def get_review(
        self,
        invoice_id: str,
    ) -> InvoiceReviewResponse | None:
        target = self._safe_file_path(invoice_id, "review")
        with self._lock:
            if not target.is_file():
                return None
            raw = target.read_text(encoding="utf-8")
        return InvoiceReviewResponse.model_validate_json(raw)


class SqlExtractionStore:
    """SQLAlchemy-backed store persisting text, structured data, line items, verification, and review history."""

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url

    def _require_invoice(self, session, invoice_id: str) -> InvoiceORM:
        row = session.get(InvoiceORM, invoice_id)
        if row is None:
            raise KeyError(f"Invoice '{invoice_id}' not found in database.")
        return row

    def save_text_extraction(
        self,
        result: InvoiceTextExtractionResponse,
    ) -> InvoiceTextExtractionResponse:
        with session_scope(self._database_url) as session:
            row = self._require_invoice(session, result.invoice_id)
            row.text_extraction_json = result.model_dump_json(indent=2)
        return result

    def get_text_extraction(
        self,
        invoice_id: str,
    ) -> InvoiceTextExtractionResponse | None:
        with session_scope(self._database_url) as session:
            row = session.get(InvoiceORM, invoice_id)
            if row is None or not row.text_extraction_json:
                return None
            return InvoiceTextExtractionResponse.model_validate_json(
                row.text_extraction_json
            )

    def save_data_extraction(
        self,
        result: InvoiceDataExtractionResponse,
    ) -> InvoiceDataExtractionResponse:
        with session_scope(self._database_url) as session:
            stmt = (
                select(InvoiceORM)
                .options(joinedload(InvoiceORM.line_items))
                .where(InvoiceORM.id == result.invoice_id)
            )
            row = session.scalar(stmt)
            if row is None:
                raise KeyError(f"Invoice '{result.invoice_id}' not found in database.")

            data = result.data
            row.vendor_name = data.vendor_name
            row.vendor_address = data.vendor_address
            row.vendor_tax_id = data.vendor_tax_id
            row.invoice_number = data.invoice_number
            row.invoice_date = data.invoice_date
            row.due_date = data.due_date
            row.currency = data.currency
            row.purchase_order_number = data.purchase_order_number
            row.subtotal = data.subtotal
            row.tax_amount = data.tax_amount
            row.discount_amount = data.discount_amount
            row.shipping_amount = data.shipping_amount
            row.grand_total = data.grand_total

            row.line_items.clear()
            session.flush()
            for idx, item in enumerate(data.line_items):
                row.line_items.append(
                    LineItemORM(
                        position=idx,
                        description=item.description,
                        quantity=item.quantity,
                        unit_price=item.unit_price,
                        tax_rate=item.tax_rate,
                        line_total=item.amount,
                    )
                )

            meta_payload = {
                "extraction_status": result.extraction_status,
                "model_name": result.model_name,
                "extracted_at": result.extracted_at.isoformat(),
                "evidence": [ev.model_dump(mode="json") for ev in result.evidence],
                "warnings": result.warnings,
                "raw_response": result.raw_response,
            }
            row.data_extraction_meta_json = json.dumps(meta_payload)
        return result

    def get_data_extraction(
        self,
        invoice_id: str,
    ) -> InvoiceDataExtractionResponse | None:
        with session_scope(self._database_url) as session:
            stmt = (
                select(InvoiceORM)
                .options(joinedload(InvoiceORM.line_items))
                .where(InvoiceORM.id == invoice_id)
            )
            row = session.scalar(stmt)
            if row is None or not row.data_extraction_meta_json:
                return None

            meta = json.loads(row.data_extraction_meta_json)
            line_items = [
                InvoiceLineItem(
                    description=item.description,
                    quantity=_clean_decimal(item.quantity, min_places=0),
                    unit_price=_clean_decimal(item.unit_price, min_places=2),
                    tax_rate=_clean_decimal(item.tax_rate, min_places=0),
                    amount=_clean_decimal(item.line_total, min_places=2),
                )
                for item in row.line_items
            ]
            data = InvoiceExtractedData(
                vendor_name=row.vendor_name,
                vendor_address=row.vendor_address,
                vendor_tax_id=row.vendor_tax_id,
                invoice_number=row.invoice_number,
                invoice_date=row.invoice_date,
                due_date=row.due_date,
                currency=row.currency,
                purchase_order_number=row.purchase_order_number,
                subtotal=_clean_decimal(row.subtotal, min_places=2),
                tax_amount=_clean_decimal(row.tax_amount, min_places=2),
                discount_amount=_clean_decimal(row.discount_amount, min_places=2),
                shipping_amount=_clean_decimal(row.shipping_amount, min_places=2),
                grand_total=_clean_decimal(row.grand_total, min_places=2),
                line_items=line_items,
            )
            return InvoiceDataExtractionResponse(
                invoice_id=row.id,
                extraction_status=str(meta.get("extraction_status", "completed")),
                model_name=str(meta.get("model_name", "")),
                extracted_at=_ensure_utc(
                    datetime.fromisoformat(str(meta["extracted_at"]))
                ),
                data=data,
                evidence=[
                    FieldEvidence.model_validate(ev)
                    for ev in meta.get("evidence", [])
                ],
                warnings=[str(w) for w in meta.get("warnings", [])],
                raw_response=meta.get("raw_response"),
            )

    def save_verification(
        self,
        result: InvoiceVerificationResponse,
    ) -> InvoiceVerificationResponse:
        with session_scope(self._database_url) as session:
            stmt = (
                select(InvoiceORM)
                .options(joinedload(InvoiceORM.verification_results))
                .where(InvoiceORM.id == result.invoice_id)
            )
            row = session.scalar(stmt)
            if row is None:
                raise KeyError(f"Invoice '{result.invoice_id}' not found in database.")

            row.verification_status = result.verification_status
            row.verification_results.clear()
            session.flush()

            ordered = result.all_checks or [
                *result.checks_failed,
                *result.warnings,
                *result.checks_passed,
                *result.checks_skipped,
            ]
            for check in ordered:
                row.verification_results.append(
                    VerificationResultORM(
                        check_name=check.check_name,
                        result=check.status,
                        explanation=check.message,
                        details_json=json.dumps(check.details),
                        timestamp=result.verified_at,
                    )
                )

            meta_payload = {
                "verified_at": result.verified_at.isoformat(),
                "duplicate_matches": [
                    match.model_dump(mode="json") for match in result.duplicate_matches
                ],
            }
            row.verification_meta_json = json.dumps(meta_payload)
        return result

    def get_verification(
        self,
        invoice_id: str,
    ) -> InvoiceVerificationResponse | None:
        with session_scope(self._database_url) as session:
            stmt = (
                select(InvoiceORM)
                .options(joinedload(InvoiceORM.verification_results))
                .where(InvoiceORM.id == invoice_id)
            )
            row = session.scalar(stmt)
            if row is None or not row.verification_meta_json or not row.verification_status:
                return None

            meta = json.loads(row.verification_meta_json)
            checks = [
                VerificationCheckResult(
                    check_name=vr.check_name,
                    status=vr.result,  # type: ignore[arg-type]
                    message=vr.explanation,
                    details=json.loads(vr.details_json) if vr.details_json else {},
                )
                for vr in row.verification_results
            ]
            return InvoiceVerificationResponse(
                invoice_id=row.id,
                verification_status=row.verification_status,  # type: ignore[arg-type]
                checks_passed=[c for c in checks if c.status == "passed"],
                checks_failed=[c for c in checks if c.status == "failed"],
                warnings=[c for c in checks if c.status == "warning"],
                checks_skipped=[c for c in checks if c.status == "skipped"],
                all_checks=checks,
                duplicate_matches=[
                    DuplicateMatch.model_validate(m)
                    for m in meta.get("duplicate_matches", [])
                ],
                verified_at=_ensure_utc(
                    datetime.fromisoformat(str(meta["verified_at"]))
                ),
            )

    def save_review(
        self,
        result: InvoiceReviewResponse,
    ) -> InvoiceReviewResponse:
        with session_scope(self._database_url) as session:
            stmt = (
                select(InvoiceORM)
                .options(joinedload(InvoiceORM.review_history))
                .where(InvoiceORM.id == result.invoice_id)
            )
            row = session.scalar(stmt)
            if row is None:
                raise KeyError(f"Invoice '{result.invoice_id}' not found in database.")

            meta_payload = {
                "review_status": result.review_status,
                "reviewed_by": result.reviewed_by,
                "auth_note": result.auth_note,
                "approved_at": (
                    result.approved_at.isoformat() if result.approved_at else None
                ),
                "rejected_at": (
                    result.rejected_at.isoformat() if result.rejected_at else None
                ),
                "approval_note": result.approval_note,
                "rejection_reason": result.rejection_reason,
                "last_edited_at": (
                    result.last_edited_at.isoformat() if result.last_edited_at else None
                ),
                "last_edited_by": result.last_edited_by,
                "edited_fields": result.edited_fields,
                "duplicate_resolution": (
                    result.duplicate_resolution.model_dump(mode="json")
                    if result.duplicate_resolution
                    else None
                ),
            }
            row.review_meta_json = json.dumps(meta_payload)

            # Review history is strictly append-only so prior entries are always preserved.
            existing_count = len(row.review_history)
            if len(result.history) > existing_count:
                for entry in result.history[existing_count:]:
                    row.review_history.append(
                        ReviewHistoryORM(
                            action=entry.action,
                            changed_field=entry.changed_field,
                            previous_value=entry.previous_value,
                            new_value=entry.new_value,
                            reason=entry.reason,
                            summary=entry.summary,
                            timestamp=entry.timestamp,
                            reviewer_identifier=entry.actor,
                        )
                    )
        return result

    def get_review(
        self,
        invoice_id: str,
    ) -> InvoiceReviewResponse | None:
        with session_scope(self._database_url) as session:
            stmt = (
                select(InvoiceORM)
                .options(joinedload(InvoiceORM.review_history))
                .where(InvoiceORM.id == invoice_id)
            )
            row = session.scalar(stmt)
            if row is None or not row.review_meta_json:
                return None

            meta = json.loads(row.review_meta_json)
            dup_res = meta.get("duplicate_resolution")
            history = [
                ReviewHistoryEntry(
                    action=h.action,  # type: ignore[arg-type]
                    actor=h.reviewer_identifier,
                    timestamp=_ensure_utc(h.timestamp),
                    summary=h.summary or h.action,
                    changed_field=h.changed_field,
                    previous_value=h.previous_value,
                    new_value=h.new_value,
                    changed_fields=[h.changed_field] if h.changed_field else [],
                    reason=h.reason,
                )
                for h in row.review_history
            ]
            return InvoiceReviewResponse(
                invoice_id=row.id,
                review_status=meta.get("review_status", "Pending Review"),
                reviewed_by=meta.get("reviewed_by"),
                auth_note=meta.get(
                    "auth_note",
                    "Demo User (user authentication is not implemented in this prototype)",
                ),
                approved_at=(
                    _ensure_utc(datetime.fromisoformat(meta["approved_at"]))
                    if meta.get("approved_at")
                    else None
                ),
                rejected_at=(
                    _ensure_utc(datetime.fromisoformat(meta["rejected_at"]))
                    if meta.get("rejected_at")
                    else None
                ),
                approval_note=meta.get("approval_note"),
                rejection_reason=meta.get("rejection_reason"),
                last_edited_at=(
                    _ensure_utc(datetime.fromisoformat(meta["last_edited_at"]))
                    if meta.get("last_edited_at")
                    else None
                ),
                last_edited_by=meta.get("last_edited_by"),
                edited_fields=[str(f) for f in meta.get("edited_fields", [])],
                duplicate_resolution=(
                    DuplicateResolutionRecord.model_validate(dup_res)
                    if dup_res
                    else None
                ),
                history=history,
            )
