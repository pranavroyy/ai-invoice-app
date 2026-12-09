from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends, File, UploadFile, status

from app.core.config import Settings, get_settings
from app.schemas.invoice import (
    InvoiceDataExtractionResponse,
    InvoiceExtractionStateResponse,
    InvoiceResponse,
    InvoiceTextExtractionResponse,
    InvoiceVerificationResponse,
)
from app.services.extraction_storage import JsonExtractionStore
from app.services.gemini_extraction_service import GeminiInvoiceDataService
from app.services.invoice_service import InvoiceService
from app.services.invoice_storage import JsonInvoiceRepository
from app.services.text_extraction_service import TextExtractionService
from app.services.verification_service import InvoiceVerificationService

router = APIRouter(prefix="/api/invoices", tags=["invoices"])


@lru_cache
def _get_repository(metadata_path_str: str) -> JsonInvoiceRepository:
    return JsonInvoiceRepository(Path(metadata_path_str))


@lru_cache
def _get_extraction_store(extractions_dir_str: str) -> JsonExtractionStore:
    return JsonExtractionStore(Path(extractions_dir_str))


def get_invoice_service(
    settings: Settings = Depends(get_settings),
) -> InvoiceService:
    repository = _get_repository(str(settings.metadata_path.resolve()))
    return InvoiceService(settings=settings, repository=repository)


def get_text_extraction_service(
    settings: Settings = Depends(get_settings),
) -> TextExtractionService:
    return TextExtractionService(settings=settings)


def get_extraction_store(
    settings: Settings = Depends(get_settings),
) -> JsonExtractionStore:
    return _get_extraction_store(str(settings.extractions_path.resolve()))


def get_gemini_extraction_service(
    settings: Settings = Depends(get_settings),
) -> GeminiInvoiceDataService:
    return GeminiInvoiceDataService(settings=settings)


def get_verification_service(
    settings: Settings = Depends(get_settings),
) -> InvoiceVerificationService:
    return InvoiceVerificationService(settings=settings)


@router.post(
    "/upload",
    response_model=InvoiceResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_invoice(
    file: UploadFile = File(...),
    service: InvoiceService = Depends(get_invoice_service),
) -> InvoiceResponse:
    """Validate and store a single uploaded invoice file."""
    return await service.upload_invoice(file)


@router.get("", response_model=list[InvoiceResponse])
def list_invoices(
    service: InvoiceService = Depends(get_invoice_service),
) -> list[InvoiceResponse]:
    """Return all uploaded invoices ordered newest first."""
    return service.list_invoices()


@router.get("/{invoice_id}", response_model=InvoiceResponse)
def get_invoice(
    invoice_id: str,
    service: InvoiceService = Depends(get_invoice_service),
) -> InvoiceResponse:
    """Return details of a single uploaded invoice."""
    return service.get_invoice(invoice_id)


@router.get(
    "/{invoice_id}/extraction-state",
    response_model=InvoiceExtractionStateResponse,
)
def get_extraction_state(
    invoice_id: str,
    invoice_service: InvoiceService = Depends(get_invoice_service),
    extraction_store: JsonExtractionStore = Depends(get_extraction_store),
) -> InvoiceExtractionStateResponse:
    """Return any saved Phase 2 text and Phase 3 structured data for an invoice."""
    record = invoice_service.get_invoice_record(invoice_id)
    return InvoiceExtractionStateResponse(
        text_extraction=extraction_store.get_text_extraction(record.id),
        data_extraction=extraction_store.get_data_extraction(record.id),
        verification=extraction_store.get_verification(record.id),
    )


@router.post(
    "/{invoice_id}/extract-text",
    response_model=InvoiceTextExtractionResponse,
)
def extract_invoice_text(
    invoice_id: str,
    invoice_service: InvoiceService = Depends(get_invoice_service),
    extraction_service: TextExtractionService = Depends(get_text_extraction_service),
    extraction_store: JsonExtractionStore = Depends(get_extraction_store),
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
    extraction_store: JsonExtractionStore = Depends(get_extraction_store),
    gemini_service: GeminiInvoiceDataService = Depends(get_gemini_extraction_service),
) -> InvoiceDataExtractionResponse:
    """Extract structured invoice data from previously extracted text using Gemini."""
    record = invoice_service.get_invoice_record(invoice_id)
    text_extraction = extraction_store.get_text_extraction(record.id)
    result = gemini_service.extract_data(
        invoice_id=record.id,
        text_extraction=text_extraction,
    )
    extraction_store.save_data_extraction(result)
    return result


@router.post(
    "/{invoice_id}/verify",
    response_model=InvoiceVerificationResponse,
)
def verify_invoice(
    invoice_id: str,
    invoice_service: InvoiceService = Depends(get_invoice_service),
    extraction_store: JsonExtractionStore = Depends(get_extraction_store),
    verification_service: InvoiceVerificationService = Depends(get_verification_service),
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
    return result
