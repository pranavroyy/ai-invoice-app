from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Body, Depends, File, Header, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse

from app.core.config import Settings, get_settings
from app.schemas.invoice import (
    ApproveInvoiceRequest,
    InvoiceDataExtractionResponse,
    InvoiceDataUpdateRequest,
    InvoiceDataUpdateResponse,
    InvoiceExtractionStateResponse,
    InvoiceResponse,
    InvoiceReviewActionResponse,
    InvoiceTextExtractionResponse,
    InvoiceVerificationResponse,
    RejectInvoiceRequest,
    ResolveDuplicateRequest,
)
from app.services.extraction_storage import SqlExtractionStore
from app.services.gemini_extraction_service import GeminiInvoiceDataService
from app.services.invoice_service import InvoiceService
from app.services.invoice_storage import SqlInvoiceRepository
from app.services.review_service import InvoiceReviewService, resolve_reviewer_identity
from app.services.text_extraction_service import TextExtractionService
from app.services.verification_service import InvoiceVerificationService

router = APIRouter(prefix="/api/invoices", tags=["invoices"])


@lru_cache
def _get_repository(database_url: str) -> SqlInvoiceRepository:
    return SqlInvoiceRepository(database_url)


@lru_cache
def _get_extraction_store(database_url: str) -> SqlExtractionStore:
    return SqlExtractionStore(database_url)


def get_invoice_service(
    settings: Settings = Depends(get_settings),
) -> InvoiceService:
    repository = _get_repository(settings.resolved_database_url)
    return InvoiceService(settings=settings, repository=repository)


def get_text_extraction_service(
    settings: Settings = Depends(get_settings),
) -> TextExtractionService:
    return TextExtractionService(settings=settings)


def get_extraction_store(
    settings: Settings = Depends(get_settings),
) -> SqlExtractionStore:
    return _get_extraction_store(settings.resolved_database_url)


def get_gemini_extraction_service(
    settings: Settings = Depends(get_settings),
) -> GeminiInvoiceDataService:
    return GeminiInvoiceDataService(settings=settings)


def get_verification_service(
    settings: Settings = Depends(get_settings),
) -> InvoiceVerificationService:
    return InvoiceVerificationService(settings=settings)


def get_review_service(
    invoice_service: InvoiceService = Depends(get_invoice_service),
    extraction_store: SqlExtractionStore = Depends(get_extraction_store),
    verification_service: InvoiceVerificationService = Depends(get_verification_service),
) -> InvoiceReviewService:
    return InvoiceReviewService(
        invoice_service=invoice_service,
        extraction_store=extraction_store,
        verification_service=verification_service,
    )


@router.post(
    "/upload",
    response_model=InvoiceResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_invoice(
    file: UploadFile = File(...),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    service: InvoiceService = Depends(get_invoice_service),
) -> InvoiceResponse:
    """Validate and store a single uploaded invoice file (idempotent when Idempotency-Key is supplied)."""
    return await service.upload_invoice(file, idempotency_key=idempotency_key)


@router.get("", response_model=list[InvoiceResponse])
def list_invoices(
    vendor: str | None = Query(default=None, description="Case-insensitive vendor name search"),
    invoice_number: str | None = Query(
        default=None, description="Case-insensitive invoice number search"
    ),
    verification_status: str | None = Query(
        default=None,
        description="Filter by verification status (Verified, Needs Review, Potential Duplicate, Unverified)",
    ),
    service: InvoiceService = Depends(get_invoice_service),
) -> list[InvoiceResponse]:
    """Return uploaded invoices ordered newest first, with optional search and status filters."""
    return service.list_invoices(
        vendor=vendor,
        invoice_number=invoice_number,
        verification_status=verification_status,
    )


@router.get("/{invoice_id}", response_model=InvoiceResponse)
def get_invoice(
    invoice_id: str,
    service: InvoiceService = Depends(get_invoice_service),
) -> InvoiceResponse:
    """Return details of a single uploaded invoice."""
    return service.get_invoice(invoice_id)


@router.get("/{invoice_id}/file")
def get_invoice_file(
    invoice_id: str,
    invoice_service: InvoiceService = Depends(get_invoice_service),
    settings: Settings = Depends(get_settings),
) -> FileResponse:
    """Serve the original uploaded invoice PDF or image inline for review preview."""
    record = invoice_service.get_invoice_record(invoice_id)
    upload_dir = settings.upload_path.resolve()
    file_path = (upload_dir / record.stored_filename).resolve()

    if file_path.parent != upload_dir or not file_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Stored invoice file could not be found.",
        )

    return FileResponse(
        path=file_path,
        media_type=record.content_type,
        filename=record.original_filename,
        content_disposition_type="inline",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(
    "/{invoice_id}/extraction-state",
    response_model=InvoiceExtractionStateResponse,
)
def get_extraction_state(
    invoice_id: str,
    invoice_service: InvoiceService = Depends(get_invoice_service),
    extraction_store: SqlExtractionStore = Depends(get_extraction_store),
) -> InvoiceExtractionStateResponse:
    """Return any saved Phase 2 text, Phase 3 data, Phase 4 verification, and Phase 5 review state."""
    record = invoice_service.get_invoice_record(invoice_id)
    return InvoiceExtractionStateResponse(
        text_extraction=extraction_store.get_text_extraction(record.id),
        data_extraction=extraction_store.get_data_extraction(record.id),
        verification=extraction_store.get_verification(record.id),
        review=extraction_store.get_review(record.id),
    )


@router.post(
    "/{invoice_id}/extract-text",
    response_model=InvoiceTextExtractionResponse,
)
def extract_invoice_text(
    invoice_id: str,
    invoice_service: InvoiceService = Depends(get_invoice_service),
    extraction_service: TextExtractionService = Depends(get_text_extraction_service),
    extraction_store: SqlExtractionStore = Depends(get_extraction_store),
) -> InvoiceTextExtractionResponse:
    """Extract selectable text and/or OCR text from an uploaded invoice."""
    record = invoice_service.get_invoice_record(invoice_id)
    result = extraction_service.extract_text(record)
    extraction_store.save_text_extraction(result)
    return result


@router.post(
    "/{invoice_id}/extract-data",
    response_model=InvoiceDataExtractionResponse,
)
def extract_invoice_data(
    invoice_id: str,
    invoice_service: InvoiceService = Depends(get_invoice_service),
    extraction_store: SqlExtractionStore = Depends(get_extraction_store),
    gemini_service: GeminiInvoiceDataService = Depends(get_gemini_extraction_service),
    review_service: InvoiceReviewService = Depends(get_review_service),
) -> InvoiceDataExtractionResponse:
    """Extract structured invoice data from previously extracted text using Gemini."""
    record = invoice_service.get_invoice_record(invoice_id)
    text_extraction = extraction_store.get_text_extraction(record.id)
    result = gemini_service.extract_data(
        invoice_id=record.id,
        text_extraction=text_extraction,
    )
    extraction_store.save_data_extraction(result)
    review_service.reset_on_reextraction(record.id)
    if record.status != "Pending Review":
        invoice_service.update_status(record.id, "Pending Review")
    return result


@router.put(
    "/{invoice_id}/data",
    response_model=InvoiceDataUpdateResponse,
)
def update_invoice_data(
    invoice_id: str,
    payload: InvoiceDataUpdateRequest,
    request: Request,
    review_service: InvoiceReviewService = Depends(get_review_service),
) -> InvoiceDataUpdateResponse:
    """Persist human edits to extracted invoice fields and automatically re-run verification."""
    actor = resolve_reviewer_identity(request)
    return review_service.update_extracted_data(
        invoice_id=invoice_id,
        payload=payload,
        actor=actor,
    )


@router.post(
    "/{invoice_id}/verify",
    response_model=InvoiceVerificationResponse,
)
def verify_invoice(
    invoice_id: str,
    invoice_service: InvoiceService = Depends(get_invoice_service),
    extraction_store: SqlExtractionStore = Depends(get_extraction_store),
    verification_service: InvoiceVerificationService = Depends(get_verification_service),
    review_service: InvoiceReviewService = Depends(get_review_service),
) -> InvoiceVerificationResponse:
    """Run deterministic accounting, date, and duplicate checks on extracted data."""
    record = invoice_service.get_invoice_record(invoice_id)
    data_extraction = extraction_store.get_data_extraction(record.id)
    existing_records = invoice_service.list_invoice_records()
    result = verification_service.verify_invoice(
        invoice_id=record.id,
        data_extraction=data_extraction,
        existing_invoices=existing_records,
        get_data_extraction=extraction_store.get_data_extraction,
    )
    extraction_store.save_verification(result)
    review_service.sync_after_verify(record.id, result)
    if record.status == "Uploaded":
        invoice_service.update_status(record.id, "Pending Review")
    return result


@router.post(
    "/{invoice_id}/resolve-duplicate",
    response_model=InvoiceReviewActionResponse,
)
def resolve_invoice_duplicate(
    invoice_id: str,
    payload: ResolveDuplicateRequest,
    request: Request,
    review_service: InvoiceReviewService = Depends(get_review_service),
) -> InvoiceReviewActionResponse:
    """Explicitly resolve a potential duplicate flag with a recorded justification."""
    actor = resolve_reviewer_identity(request)
    return review_service.resolve_duplicate(
        invoice_id=invoice_id,
        decision=payload.decision,
        reason=payload.reason,
        actor=actor,
    )


@router.post(
    "/{invoice_id}/approve",
    response_model=InvoiceReviewActionResponse,
)
def approve_invoice(
    invoice_id: str,
    request: Request,
    payload: ApproveInvoiceRequest | None = Body(default=None),
    review_service: InvoiceReviewService = Depends(get_review_service),
) -> InvoiceReviewActionResponse:
    """Approve an invoice after mandatory verification checks and duplicate resolution pass."""
    actor = resolve_reviewer_identity(request)
    return review_service.approve_invoice(
        invoice_id=invoice_id,
        note=payload.note if payload else None,
        actor=actor,
    )


@router.post(
    "/{invoice_id}/reject",
    response_model=InvoiceReviewActionResponse,
)
def reject_invoice(
    invoice_id: str,
    payload: RejectInvoiceRequest,
    request: Request,
    review_service: InvoiceReviewService = Depends(get_review_service),
) -> InvoiceReviewActionResponse:
    """Reject an invoice with a mandatory recorded reason."""
    actor = resolve_reviewer_identity(request)
    return review_service.reject_invoice(
        invoice_id=invoice_id,
        reason=payload.reason,
        actor=actor,
    )
