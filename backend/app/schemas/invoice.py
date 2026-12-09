from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from pydantic import BaseModel, Field, field_validator


def _empty_str_to_none(value: object) -> object:
    if isinstance(value, str) and not value.strip():
        return None
    return value


class InvoiceResponse(BaseModel):
    """Public API representation of an uploaded invoice (never exposes private file paths)."""

    id: str
    original_filename: str
    file_type: str
    content_type: str
    file_size: int
    uploaded_at: datetime
    status: str
    vendor_name: str | None = None
    invoice_number: str | None = None
    invoice_date: date | None = None
    currency: str | None = None
    grand_total: Decimal | None = None
    verification_status: str | None = None


class ExtractedPage(BaseModel):
    """Extracted text content for a single invoice page."""

    page_number: int
    extracted_text: str


class InvoiceTextExtractionResponse(BaseModel):
    """Response payload for POST /api/invoices/{invoice_id}/extract-text."""

    invoice_id: str
    extraction_status: str
    extraction_method: str
    page_count: int
    pages: list[ExtractedPage]
    combined_text: str
    warnings: list[str]
    extracted_at: datetime


class InvoiceLineItem(BaseModel):
    """Structured line item extracted from an invoice."""

    description: str | None = None
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    tax_rate: Decimal | None = None
    amount: Decimal | None = None

    @field_validator("description", "quantity", "unit_price", "tax_rate", "amount", mode="before")
    @classmethod
    def normalize_blank(cls, value: object) -> object:
        return _empty_str_to_none(value)


class InvoiceExtractedData(BaseModel):
    """Structured invoice header and total fields extracted via Gemini."""

    vendor_name: str | None = None
    vendor_address: str | None = None
    vendor_tax_id: str | None = None
    invoice_number: str | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    currency: str | None = None
    purchase_order_number: str | None = None
    subtotal: Decimal | None = None
    tax_amount: Decimal | None = None
    discount_amount: Decimal | None = None
    shipping_amount: Decimal | None = None
    grand_total: Decimal | None = None
    line_items: list[InvoiceLineItem] = Field(default_factory=list)

    @field_validator(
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
        mode="before",
    )
    @classmethod
    def normalize_blank(cls, value: object) -> object:
        return _empty_str_to_none(value)


class FieldEvidence(BaseModel):
    """Short verbatim text snippet supporting an extracted invoice field."""

    field_name: str
    snippet: str


class InvoiceDataExtractionResponse(BaseModel):
    """Response payload for POST /api/invoices/{invoice_id}/extract-data."""

    invoice_id: str
    extraction_status: str
    model_name: str
    extracted_at: datetime
    data: InvoiceExtractedData
    evidence: list[FieldEvidence] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    raw_response: str | None = None


VerificationStatus = Literal["Verified", "Needs Review", "Potential Duplicate"]
CheckStatus = Literal["passed", "failed", "warning", "skipped"]


class VerificationCheckResult(BaseModel):
    """Outcome of a single deterministic verification rule."""

    check_name: str
    status: CheckStatus
    message: str
    details: dict[str, str | None] = Field(default_factory=dict)


class DuplicateMatch(BaseModel):
    """Existing invoice identified as a potential duplicate."""

    invoice_id: str
    original_filename: str | None = None
    vendor_name: str | None = None
    invoice_number: str | None = None
    invoice_date: date | None = None
    grand_total: Decimal | None = None
    currency: str | None = None
    amount_matches: bool = False
    date_matches: bool = False
    match_reason: str


class InvoiceVerificationResponse(BaseModel):
    """Response payload for POST /api/invoices/{invoice_id}/verify."""

    invoice_id: str
    verification_status: VerificationStatus
    checks_passed: list[VerificationCheckResult] = Field(default_factory=list)
    checks_failed: list[VerificationCheckResult] = Field(default_factory=list)
    warnings: list[VerificationCheckResult] = Field(default_factory=list)
    checks_skipped: list[VerificationCheckResult] = Field(default_factory=list)
    all_checks: list[VerificationCheckResult] = Field(default_factory=list)
    duplicate_matches: list[DuplicateMatch] = Field(default_factory=list)
    verified_at: datetime


ReviewDecisionStatus = Literal["Pending Review", "Approved", "Rejected"]
DuplicateResolutionDecision = Literal[
    "not_a_duplicate",
    "legitimate_reissue",
    "other_verified",
]
ReviewHistoryAction = Literal[
    "edited_data",
    "verified",
    "duplicate_resolved",
    "approved",
    "rejected",
]


class DuplicateResolutionRecord(BaseModel):
    """Recorded human resolution for a potential duplicate invoice flag."""

    resolved: bool = True
    decision: DuplicateResolutionDecision
    reason: str
    resolved_by: str
    resolved_at: datetime
    matched_invoice_ids: list[str] = Field(default_factory=list)


class ReviewHistoryEntry(BaseModel):
    """Single audit-trail entry for human edits, verification, and review actions."""

    action: ReviewHistoryAction
    actor: str
    timestamp: datetime
    summary: str
    changed_field: str | None = None
    previous_value: str | None = None
    new_value: str | None = None
    changed_fields: list[str] = Field(default_factory=list)
    reason: str | None = None


class InvoiceReviewResponse(BaseModel):
    """Persisted human review state and audit history for an invoice."""

    invoice_id: str
    review_status: ReviewDecisionStatus = "Pending Review"
    reviewed_by: str | None = None
    auth_note: str = "Demo User (user authentication is not implemented in this prototype)"
    approved_at: datetime | None = None
    rejected_at: datetime | None = None
    approval_note: str | None = None
    rejection_reason: str | None = None
    last_edited_at: datetime | None = None
    last_edited_by: str | None = None
    edited_fields: list[str] = Field(default_factory=list)
    duplicate_resolution: DuplicateResolutionRecord | None = None
    history: list[ReviewHistoryEntry] = Field(default_factory=list)


class InvoiceDataUpdateRequest(InvoiceExtractedData):
    """Payload for updating extracted invoice fields during human review."""


class InvoiceDataUpdateResponse(BaseModel):
    """Response returned after saving edits and re-running verification."""

    invoice: InvoiceResponse
    data_extraction: InvoiceDataExtractionResponse
    verification: InvoiceVerificationResponse
    review: InvoiceReviewResponse


class ResolveDuplicateRequest(BaseModel):
    """Request payload to explicitly resolve a potential duplicate warning."""

    decision: DuplicateResolutionDecision
    reason: str


class ApproveInvoiceRequest(BaseModel):
    """Optional approval note payload."""

    note: str | None = None


class RejectInvoiceRequest(BaseModel):
    """Request payload requiring a rejection reason."""

    reason: str


class InvoiceReviewActionResponse(BaseModel):
    """Response returned after duplicate resolution, approval, or rejection."""

    invoice: InvoiceResponse
    review: InvoiceReviewResponse


class InvoiceExtractionStateResponse(BaseModel):
    """Saved Phase 2 text, Phase 3 data, Phase 4 verification, and Phase 5 review state."""

    text_extraction: InvoiceTextExtractionResponse | None = None
    data_extraction: InvoiceDataExtractionResponse | None = None
    verification: InvoiceVerificationResponse | None = None
    review: InvoiceReviewResponse | None = None
