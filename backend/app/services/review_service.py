from datetime import datetime, timezone
import json
from typing import Callable, Protocol

from fastapi import HTTPException, Request, status

from app.models.invoice import InvoiceRecord
from app.schemas.invoice import (
    DuplicateResolutionDecision,
    DuplicateResolutionRecord,
    InvoiceDataExtractionResponse,
    InvoiceDataUpdateRequest,
    InvoiceDataUpdateResponse,
    InvoiceExtractedData,
    InvoiceResponse,
    InvoiceReviewActionResponse,
    InvoiceReviewResponse,
    InvoiceVerificationResponse,
    ReviewHistoryEntry,
)
from app.services.invoice_service import InvoiceService
from app.services.verification_service import InvoiceVerificationService


class ExtractionStoreProtocol(Protocol):
    def get_data_extraction(self, invoice_id: str) -> InvoiceDataExtractionResponse | None: ...
    def save_data_extraction(
        self, result: InvoiceDataExtractionResponse
    ) -> InvoiceDataExtractionResponse: ...
    def get_verification(self, invoice_id: str) -> InvoiceVerificationResponse | None: ...
    def save_verification(
        self, result: InvoiceVerificationResponse
    ) -> InvoiceVerificationResponse: ...
    def get_review(self, invoice_id: str) -> InvoiceReviewResponse | None: ...
    def save_review(self, result: InvoiceReviewResponse) -> InvoiceReviewResponse: ...

DEFAULT_DEMO_REVIEWER = "Demo User (unauthenticated)"

_HEADER_FIELDS = (
    "vendor_name",
    "vendor_address",
    "vendor_tax_id",
    "invoice_number",
    "invoice_date",
    "due_date",
    "currency",
    "purchase_order_number",
    "subtotal",
    "tax_amount",
    "discount_amount",
    "shipping_amount",
    "grand_total",
)


def resolve_reviewer_identity(request: Request | None = None) -> str:
    """Return authenticated user identity when present, otherwise explicit demo user label."""
    if request is not None:
        state_user = getattr(request.state, "user", None)
        if isinstance(state_user, str) and state_user.strip():
            return state_user.strip()
    return DEFAULT_DEMO_REVIEWER


def _serialize_field_value(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, list):
        return json.dumps(
            [
                item.model_dump(mode="json") if hasattr(item, "model_dump") else item
                for item in value
            ]
        )
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _compute_field_diffs(
    previous: InvoiceExtractedData,
    updated: InvoiceExtractedData,
) -> list[tuple[str, str | None, str | None]]:
    diffs: list[tuple[str, str | None, str | None]] = []
    for field_name in _HEADER_FIELDS:
        old_val = getattr(previous, field_name)
        new_val = getattr(updated, field_name)
        if old_val != new_val:
            diffs.append(
                (
                    field_name,
                    _serialize_field_value(old_val),
                    _serialize_field_value(new_val),
                )
            )
    if previous.line_items != updated.line_items:
        diffs.append(
            (
                "line_items",
                _serialize_field_value(previous.line_items),
                _serialize_field_value(updated.line_items),
            )
        )
    return diffs


def _is_duplicate_resolution_valid(
    review: InvoiceReviewResponse | None,
    verification: InvoiceVerificationResponse,
) -> bool:
    if not verification.duplicate_matches:
        return True
    if review is None or review.duplicate_resolution is None:
        return False
    resolution = review.duplicate_resolution
    if not resolution.resolved:
        return False
    current_match_ids = {match.invoice_id for match in verification.duplicate_matches}
    resolved_ids = set(resolution.matched_invoice_ids)
    return current_match_ids.issubset(resolved_ids)


class InvoiceReviewService:
    """Coordinates human edits, re-verification, duplicate resolution, and approve/reject audit trail."""

    def __init__(
        self,
        invoice_service: InvoiceService,
        extraction_store: ExtractionStoreProtocol,
        verification_service: InvoiceVerificationService,
    ) -> None:
        self._invoice_service = invoice_service
        self._store = extraction_store
        self._verification_service = verification_service

    def _get_or_init_review(self, invoice_id: str) -> InvoiceReviewResponse:
        existing = self._store.get_review(invoice_id)
        if existing is not None:
            return existing
        return InvoiceReviewResponse(invoice_id=invoice_id)

    def _run_and_save_verification(
        self,
        invoice_id: str,
        data_extraction: InvoiceDataExtractionResponse,
    ) -> InvoiceVerificationResponse:
        existing_records: list[InvoiceRecord] = self._invoice_service.list_invoice_records()
        get_data: Callable[[str], InvoiceDataExtractionResponse | None] = (
            self._store.get_data_extraction
        )
        verification = self._verification_service.verify_invoice(
            invoice_id=invoice_id,
            data_extraction=data_extraction,
            existing_invoices=existing_records,
            get_data_extraction=get_data,
        )
        return self._store.save_verification(verification)

    def update_extracted_data(
        self,
        invoice_id: str,
        payload: InvoiceDataUpdateRequest,
        actor: str,
    ) -> InvoiceDataUpdateResponse:
        self._invoice_service.get_invoice_record(invoice_id)
        existing_extraction = self._store.get_data_extraction(invoice_id)
        if existing_extraction is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Structured invoice data extraction has not been performed for this invoice. Please extract invoice data first.",
            )

        now = datetime.now(timezone.utc)
        updated_data = InvoiceExtractedData.model_validate(payload.model_dump())
        field_diffs = _compute_field_diffs(existing_extraction.data, updated_data)
        changed_fields = [field_name for field_name, _, _ in field_diffs]

        updated_extraction = InvoiceDataExtractionResponse(
            invoice_id=existing_extraction.invoice_id,
            extraction_status=existing_extraction.extraction_status,
            model_name=existing_extraction.model_name,
            extracted_at=now,
            data=updated_data,
            evidence=existing_extraction.evidence,
            warnings=existing_extraction.warnings,
            raw_response=existing_extraction.raw_response,
        )
        self._store.save_data_extraction(updated_extraction)

        verification = self._run_and_save_verification(invoice_id, updated_extraction)

        review = self._get_or_init_review(invoice_id)
        cumulative_edited = list(review.edited_fields)
        for field_name in changed_fields:
            if field_name not in cumulative_edited:
                cumulative_edited.append(field_name)

        # Invalidate previous duplicate resolution if no longer valid for current matches
        # or if key duplicate-matching fields changed.
        duplicate_resolution = review.duplicate_resolution
        if duplicate_resolution is not None:
            if (
                "vendor_name" in changed_fields
                or "invoice_number" in changed_fields
                or not verification.duplicate_matches
                or not _is_duplicate_resolution_valid(review, verification)
            ):
                duplicate_resolution = None

        history = list(review.history)
        if field_diffs:
            for field_name, prev_val, new_val in field_diffs:
                history.append(
                    ReviewHistoryEntry(
                        action="edited_data",
                        actor=actor,
                        timestamp=now,
                        summary=f"Updated {field_name}.",
                        changed_field=field_name,
                        previous_value=prev_val,
                        new_value=new_val,
                        changed_fields=[field_name],
                    )
                )
        else:
            history.append(
                ReviewHistoryEntry(
                    action="edited_data",
                    actor=actor,
                    timestamp=now,
                    summary="Saved extracted data without field changes.",
                    changed_fields=[],
                )
            )
        history.append(
            ReviewHistoryEntry(
                action="verified",
                actor=actor,
                timestamp=verification.verified_at,
                summary=f"Re-verified after edit: {verification.verification_status}.",
            )
        )

        updated_review = InvoiceReviewResponse(
            invoice_id=invoice_id,
            review_status="Pending Review",
            reviewed_by=None,
            approved_at=None,
            rejected_at=None,
            approval_note=None,
            rejection_reason=None,
            last_edited_at=now,
            last_edited_by=actor,
            edited_fields=cumulative_edited,
            duplicate_resolution=duplicate_resolution,
            history=history,
        )
        self._store.save_review(updated_review)

        updated_invoice: InvoiceResponse = self._invoice_service.update_status(
            invoice_id,
            "Pending Review",
        )

        return InvoiceDataUpdateResponse(
            invoice=updated_invoice,
            data_extraction=updated_extraction,
            verification=verification,
            review=updated_review,
        )

    def resolve_duplicate(
        self,
        invoice_id: str,
        decision: DuplicateResolutionDecision,
        reason: str,
        actor: str,
    ) -> InvoiceReviewActionResponse:
        self._invoice_service.get_invoice_record(invoice_id)
        data_extraction = self._store.get_data_extraction(invoice_id)
        verification = self._store.get_verification(invoice_id)

        if data_extraction is None or verification is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Run data extraction and verification before resolving duplicate matches.",
            )

        if data_extraction.extracted_at > verification.verified_at:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Extracted data was updated after the last verification run. Re-verify before resolving duplicates.",
            )

        if not verification.duplicate_matches:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This invoice has no active duplicate matches to resolve.",
            )

        cleaned_reason = reason.strip()
        if not cleaned_reason:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A justification reason is required to resolve a potential duplicate.",
            )

        now = datetime.now(timezone.utc)
        matched_ids = [match.invoice_id for match in verification.duplicate_matches]
        resolution = DuplicateResolutionRecord(
            resolved=True,
            decision=decision,
            reason=cleaned_reason,
            resolved_by=actor,
            resolved_at=now,
            matched_invoice_ids=matched_ids,
        )

        review = self._get_or_init_review(invoice_id)
        history = list(review.history)
        history.append(
            ReviewHistoryEntry(
                action="duplicate_resolved",
                actor=actor,
                timestamp=now,
                summary=f"Duplicate flag resolved ({decision}) for {len(matched_ids)} match(es).",
                reason=cleaned_reason,
            )
        )

        updated_review = InvoiceReviewResponse(
            invoice_id=invoice_id,
            review_status="Pending Review",
            reviewed_by=None,
            approved_at=None,
            rejected_at=None,
            approval_note=None,
            rejection_reason=None,
            last_edited_at=review.last_edited_at,
            last_edited_by=review.last_edited_by,
            edited_fields=review.edited_fields,
            duplicate_resolution=resolution,
            history=history,
        )
        self._store.save_review(updated_review)
        updated_invoice = self._invoice_service.update_status(invoice_id, "Pending Review")
        return InvoiceReviewActionResponse(invoice=updated_invoice, review=updated_review)

    def approve_invoice(
        self,
        invoice_id: str,
        note: str | None,
        actor: str,
    ) -> InvoiceReviewActionResponse:
        self._invoice_service.get_invoice_record(invoice_id)
        data_extraction = self._store.get_data_extraction(invoice_id)
        if data_extraction is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot approve invoice: structured data extraction has not been performed.",
            )

        verification = self._store.get_verification(invoice_id)
        if verification is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot approve invoice: verification has not been run.",
            )

        if data_extraction.extracted_at > verification.verified_at:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot approve invoice: extracted data changed after the last verification run. Please save and re-verify first.",
            )

        blocking_failures = [
            check
            for check in verification.checks_failed
            if check.check_name != "duplicate_detection"
        ]
        blocking_warnings = list(verification.warnings)
        if blocking_failures or blocking_warnings:
            issues = [check.message for check in (*blocking_failures, *blocking_warnings)]
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot approve invoice with unresolved verification issues: " + " ".join(issues),
            )

        review = self._get_or_init_review(invoice_id)
        if verification.duplicate_matches and not _is_duplicate_resolution_valid(
            review, verification
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot approve potential duplicate invoice until the duplicate flag is explicitly resolved and recorded.",
            )

        now = datetime.now(timezone.utc)
        cleaned_note = note.strip() if note and note.strip() else None
        history = list(review.history)
        history.append(
            ReviewHistoryEntry(
                action="approved",
                actor=actor,
                timestamp=now,
                summary="Invoice approved for processing.",
                reason=cleaned_note,
            )
        )

        updated_review = InvoiceReviewResponse(
            invoice_id=invoice_id,
            review_status="Approved",
            reviewed_by=actor,
            approved_at=now,
            rejected_at=None,
            approval_note=cleaned_note,
            rejection_reason=None,
            last_edited_at=review.last_edited_at,
            last_edited_by=review.last_edited_by,
            edited_fields=review.edited_fields,
            duplicate_resolution=review.duplicate_resolution,
            history=history,
        )
        self._store.save_review(updated_review)
        updated_invoice = self._invoice_service.update_status(invoice_id, "Approved")
        return InvoiceReviewActionResponse(invoice=updated_invoice, review=updated_review)

    def reject_invoice(
        self,
        invoice_id: str,
        reason: str,
        actor: str,
    ) -> InvoiceReviewActionResponse:
        self._invoice_service.get_invoice_record(invoice_id)
        cleaned_reason = reason.strip()
        if not cleaned_reason:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A rejection reason is required.",
            )

        now = datetime.now(timezone.utc)
        review = self._get_or_init_review(invoice_id)
        history = list(review.history)
        history.append(
            ReviewHistoryEntry(
                action="rejected",
                actor=actor,
                timestamp=now,
                summary="Invoice rejected.",
                reason=cleaned_reason,
            )
        )

        updated_review = InvoiceReviewResponse(
            invoice_id=invoice_id,
            review_status="Rejected",
            reviewed_by=actor,
            approved_at=None,
            rejected_at=now,
            approval_note=None,
            rejection_reason=cleaned_reason,
            last_edited_at=review.last_edited_at,
            last_edited_by=review.last_edited_by,
            edited_fields=review.edited_fields,
            duplicate_resolution=review.duplicate_resolution,
            history=history,
        )
        self._store.save_review(updated_review)
        updated_invoice = self._invoice_service.update_status(invoice_id, "Rejected")
        return InvoiceReviewActionResponse(invoice=updated_invoice, review=updated_review)

    def reset_on_reextraction(self, invoice_id: str) -> None:
        """Reset prior review decision if AI data extraction is re-run."""
        existing = self._store.get_review(invoice_id)
        if existing is None:
            return
        reset_review = InvoiceReviewResponse(
            invoice_id=invoice_id,
            review_status="Pending Review",
            reviewed_by=None,
            approved_at=None,
            rejected_at=None,
            approval_note=None,
            rejection_reason=None,
            last_edited_at=existing.last_edited_at,
            last_edited_by=existing.last_edited_by,
            edited_fields=[],
            duplicate_resolution=None,
            history=existing.history,
        )
        self._store.save_review(reset_review)

    def sync_after_verify(
        self,
        invoice_id: str,
        verification: InvoiceVerificationResponse,
    ) -> None:
        """Invalidate stale duplicate resolution if verification finds unmatched duplicates."""
        existing = self._store.get_review(invoice_id)
        if existing is None or existing.duplicate_resolution is None:
            return
        if _is_duplicate_resolution_valid(existing, verification):
            return
        updated_review = existing.model_copy(update={"duplicate_resolution": None})
        self._store.save_review(updated_review)
