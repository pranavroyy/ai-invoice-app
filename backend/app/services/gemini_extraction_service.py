from datetime import datetime, timezone
import json
import logging
import time
from typing import Any, Callable

from fastapi import HTTPException, status
from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from pydantic import BaseModel, Field, ValidationError

from app.core.config import Settings
from app.schemas.invoice import (
    FieldEvidence,
    InvoiceDataExtractionResponse,
    InvoiceExtractedData,
    InvoiceTextExtractionResponse,
)

MAX_RAW_RESPONSE_CHARS = 8000
logger = logging.getLogger(__name__)


class _GeminiLineItemPayload(BaseModel):
    description: str | None = None
    quantity: str | None = None
    unit_price: str | None = None
    tax_rate: str | None = None
    amount: str | None = None


class _GeminiEvidencePayload(BaseModel):
    field_name: str
    snippet: str


class _GeminiInvoicePayload(BaseModel):
    vendor_name: str | None = None
    vendor_address: str | None = None
    vendor_tax_id: str | None = None
    invoice_number: str | None = None
    invoice_date: str | None = None
    due_date: str | None = None
    currency: str | None = None
    purchase_order_number: str | None = None
    subtotal: str | None = None
    tax_amount: str | None = None
    discount_amount: str | None = None
    shipping_amount: str | None = None
    grand_total: str | None = None
    line_items: list[_GeminiLineItemPayload] = Field(default_factory=list)
    evidence: list[_GeminiEvidencePayload] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def _build_extraction_prompt(text_extraction: InvoiceTextExtractionResponse) -> str:
    return (
        "You are extracting structured accounting data from invoice text.\n"
        "Follow these rules strictly:\n"
        "1. Extract ONLY values explicitly present in the invoice text below.\n"
        "2. If a field is missing, ambiguous, or unreadable, return null for that field. NEVER guess or invent values.\n"
        "3. Preserve the original currency as printed (for example USD, AUD, GBP, EUR, or symbol if no code appears). Do not convert currencies or alter amounts.\n"
        "4. Format invoice_date and due_date as YYYY-MM-DD when clearly stated; otherwise return null.\n"
        "5. Format monetary and numeric fields (subtotal, tax_amount, discount_amount, shipping_amount, grand_total, quantity, unit_price, tax_rate, amount) as plain decimal strings without currency symbols or thousands separators (for example '1250.50'), or null if missing.\n"
        "6. In evidence, provide short verbatim snippets from the invoice text supporting extracted key fields.\n"
        "7. Add a concise note in warnings if OCR text looks incomplete or a key field is unreadable.\n\n"
        f"Source extraction method: {text_extraction.extraction_method}\n"
        f"Page count: {text_extraction.page_count}\n\n"
        "--- INVOICE TEXT START ---\n"
        f"{text_extraction.combined_text}\n"
        "--- INVOICE TEXT END ---\n"
    )


def _default_client_factory(api_key: str, timeout_seconds: int) -> genai.Client:
    return genai.Client(
        api_key=api_key,
        http_options=genai_types.HttpOptions(timeout=timeout_seconds * 1000),
    )


def _is_timeout_error(exc: Exception) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    name = type(exc).__name__.lower()
    message = str(exc).lower()
    return "timeout" in name or "timed out" in message


class GeminiInvoiceDataService:
    """Extracts validated structured invoice fields from Phase 2 text using Gemini."""

    def __init__(
        self,
        settings: Settings,
        client_factory: Callable[[str, int], Any] | None = None,
    ) -> None:
        self._settings = settings
        self._client_factory = client_factory or _default_client_factory

    def extract_data(
        self,
        invoice_id: str,
        text_extraction: InvoiceTextExtractionResponse | None,
    ) -> InvoiceDataExtractionResponse:
        if text_extraction is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Text extraction has not been performed for this invoice. Please extract text first.",
            )

        if not text_extraction.combined_text.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No extracted text is available for this invoice. Please ensure text extraction produces readable text first.",
            )

        api_key = (self._settings.gemini_api_key or "").strip()
        if not api_key:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Gemini API key is not configured on the server.",
            )

        model_name = (self._settings.gemini_model or "").strip() or "gemini-3.8-flash"
        prompt = _build_extraction_prompt(text_extraction)
        raw_text = self._call_gemini(api_key=api_key, model_name=model_name, prompt=prompt)

        return self._parse_and_validate(
            invoice_id=invoice_id,
            model_name=model_name,
            raw_text=raw_text,
        )

    def _call_gemini(self, api_key: str, model_name: str, prompt: str) -> str:
        client = self._client_factory(api_key, self._settings.gemini_timeout_seconds)
        config = genai_types.GenerateContentConfig(
            temperature=0.0,
            response_mime_type="application/json",
            response_schema=_GeminiInvoicePayload,
        )

        max_attempts = 2
        response = None
        for attempt in range(1, max_attempts + 1):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=config,
                )
                break
            except genai_errors.APIError as exc:
                err_code = getattr(exc, "code", None)
                err_upper = str(exc).upper()
                logger.warning(
                    "Gemini APIError (model=%s, code=%s, attempt=%d): %s",
                    model_name,
                    err_code,
                    attempt,
                    str(exc)[:300],
                )
                if err_code == 429 or "RESOURCE_EXHAUSTED" in err_upper or "RATE" in err_upper:
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail="Gemini API rate limit exceeded. Please wait a moment and try again.",
                    ) from exc
                if err_code in (401, 403) or "API_KEY_INVALID" in err_upper:
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail="Gemini API authentication failed. Please check server API key configuration.",
                    ) from exc
                if err_code == 404 or "NOT_FOUND" in err_upper:
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail=f"Configured Gemini model '{model_name}' is unavailable. Update GEMINI_MODEL in backend/.env.",
                    ) from exc
                if err_code == 503 or "UNAVAILABLE" in err_upper:
                    if attempt < max_attempts:
                        time.sleep(1.0)
                        continue
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="Gemini AI model is temporarily experiencing high demand (503). Please try again in a moment.",
                    ) from exc
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Gemini API request failed. Please try again later.",
                ) from exc
            except Exception as exc:
                logger.warning(
                    "Gemini request exception (model=%s): %s: %s",
                    model_name,
                    type(exc).__name__,
                    str(exc)[:300],
                )
                if _is_timeout_error(exc):
                    raise HTTPException(
                        status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                        detail="Gemini API request timed out. Please retry extraction.",
                    ) from exc
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Failed to communicate with Gemini API. Please try again later.",
                ) from exc

        raw_text = getattr(response, "text", None)
        if not raw_text or not isinstance(raw_text, str) or not raw_text.strip():
            parsed = getattr(response, "parsed", None)
            if isinstance(parsed, BaseModel):
                raw_text = parsed.model_dump_json()
            elif isinstance(parsed, dict):
                raw_text = json.dumps(parsed)
            else:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Gemini returned an empty response. Please retry extraction.",
                )

        return raw_text.strip()

    def _parse_and_validate(
        self,
        invoice_id: str,
        model_name: str,
        raw_text: str,
    ) -> InvoiceDataExtractionResponse:
        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Gemini returned an invalid JSON response. Please retry extraction.",
            ) from exc

        if not isinstance(payload, dict):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Gemini returned an unexpected response structure. Please retry extraction.",
            )

        try:
            extracted_data = InvoiceExtractedData.model_validate(payload)
        except ValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Gemini response did not match the expected invoice schema. Please retry extraction.",
            ) from exc

        evidence: list[FieldEvidence] = []
        raw_evidence = payload.get("evidence")
        if isinstance(raw_evidence, list):
            for item in raw_evidence:
                if not isinstance(item, dict):
                    continue
                field_name = str(item.get("field_name") or "").strip()
                snippet = str(item.get("snippet") or "").strip()
                if field_name and snippet:
                    evidence.append(
                        FieldEvidence(
                            field_name=field_name,
                            snippet=snippet[:240],
                        )
                    )

        warnings: list[str] = []
        raw_warnings = payload.get("warnings")
        if isinstance(raw_warnings, list):
            for item in raw_warnings:
                text = str(item).strip()
                if text and text not in warnings:
                    warnings.append(text)

        missing_key_warnings = [
            ("vendor_name", "Vendor name was not found in the extracted text."),
            ("invoice_number", "Invoice number was not found in the extracted text."),
            ("grand_total", "Grand total was not found in the extracted text."),
        ]
        for attr, message in missing_key_warnings:
            if getattr(extracted_data, attr) is None and message not in warnings:
                warnings.append(message)

        extraction_status = "completed_with_warnings" if warnings else "completed"
        safe_raw = (
            raw_text[:MAX_RAW_RESPONSE_CHARS] + "..."
            if len(raw_text) > MAX_RAW_RESPONSE_CHARS
            else raw_text
        )

        return InvoiceDataExtractionResponse(
            invoice_id=invoice_id,
            extraction_status=extraction_status,
            model_name=model_name,
            extracted_at=datetime.now(timezone.utc),
            data=extracted_data,
            evidence=evidence,
            warnings=warnings,
            raw_response=safe_raw,
        )
