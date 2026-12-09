from datetime import date, datetime, timezone
from decimal import Decimal
from difflib import SequenceMatcher
import re
from typing import Callable
import unicodedata

from fastapi import HTTPException, status

from app.core.config import Settings
from app.models.invoice import InvoiceRecord
from app.schemas.invoice import (
    DuplicateMatch,
    InvoiceDataExtractionResponse,
    InvoiceExtractedData,
    InvoiceVerificationResponse,
    VerificationCheckResult,
    VerificationStatus,
)


_LEGAL_VENDOR_SUFFIXES = frozenset(
    {
        "pty",
        "ltd",
        "limited",
        "inc",
        "incorporated",
        "llc",
        "co",
        "corp",
        "corporation",
        "plc",
        "gmbh",
        "llp",
    }
)


def _strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def normalize_vendor_name(value: str | None) -> str:
    """Normalize vendor name across accents, case, punctuation, and whitespace."""
    if not value:
        return ""
    ascii_folded = _strip_accents(value.lower())
    cleaned = re.sub(r"['’]", "", ascii_folded)
    cleaned = re.sub(r"[^a-z0-9]+", " ", cleaned)
    return " ".join(cleaned.split())


def _core_vendor_name(normalized_vendor: str) -> str:
    tokens = [
        token
        for token in normalized_vendor.split()
        if token not in _LEGAL_VENDOR_SUFFIXES
    ]
    return " ".join(tokens) if tokens else normalized_vendor


def match_vendor_similarity(norm_a: str, norm_b: str) -> str | None:
    """Return 'exact', 'similar', or None when comparing normalized vendor names."""
    if not norm_a or not norm_b:
        return None
    if norm_a == norm_b:
        return "exact"

    core_a = _core_vendor_name(norm_a)
    core_b = _core_vendor_name(norm_b)
    if not core_a or not core_b:
        return None
    if core_a == core_b:
        return "similar"

    if min(len(core_a), len(core_b)) >= 4 and (core_a in core_b or core_b in core_a):
        return "similar"

    if SequenceMatcher(None, core_a, core_b).ratio() >= 0.80:
        return "similar"

    return None


def normalize_invoice_number(value: str | None) -> str:
    """Normalize invoice number across case, punctuation, and whitespace."""
    if not value:
        return ""
    return re.sub(r"[^a-z0-9]+", "", value.lower())


class InvoiceVerificationService:
    """Runs deterministic accounting and duplicate checks on extracted invoice data."""

    def __init__(self, settings: Settings) -> None:
        self._tolerance = settings.verification_rounding_tolerance

    def verify_invoice(
        self,
        invoice_id: str,
        data_extraction: InvoiceDataExtractionResponse | None,
        existing_invoices: list[InvoiceRecord],
        get_data_extraction: Callable[[str], InvoiceDataExtractionResponse | None],
        reference_date: date | None = None,
    ) -> InvoiceVerificationResponse:
        if data_extraction is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Structured invoice data extraction has not been performed for this invoice. Please extract invoice data first.",
            )

        data = data_extraction.data
        today = reference_date or date.today()

        checks: list[VerificationCheckResult] = [
            self._check_required_fields(data),
            self._check_line_items_subtotal(data),
            self._check_grand_total(data),
            self._check_dates(data, today),
        ]

        duplicate_check, duplicate_matches = self._check_duplicates(
            current_invoice_id=invoice_id,
            data=data,
            existing_invoices=existing_invoices,
            get_data_extraction=get_data_extraction,
        )
        checks.append(duplicate_check)

        checks_passed = [c for c in checks if c.status == "passed"]
        checks_failed = [c for c in checks if c.status == "failed"]
        warnings = [c for c in checks if c.status == "warning"]
        checks_skipped = [c for c in checks if c.status == "skipped"]

        verification_status: VerificationStatus
        if duplicate_matches:
            verification_status = "Potential Duplicate"
        elif checks_failed or warnings:
            verification_status = "Needs Review"
        else:
            verification_status = "Verified"

        return InvoiceVerificationResponse(
            invoice_id=invoice_id,
            verification_status=verification_status,
            checks_passed=checks_passed,
            checks_failed=checks_failed,
            warnings=warnings,
            checks_skipped=checks_skipped,
            all_checks=checks,
            duplicate_matches=duplicate_matches,
            verified_at=datetime.now(timezone.utc),
        )

    def _check_required_fields(self, data: InvoiceExtractedData) -> VerificationCheckResult:
        required_checks = [
            ("vendor_name", "Vendor name", bool(data.vendor_name and data.vendor_name.strip())),
            ("invoice_number", "Invoice number", bool(data.invoice_number and data.invoice_number.strip())),
            ("currency", "Currency", bool(data.currency and data.currency.strip())),
            ("grand_total", "Grand total", data.grand_total is not None),
        ]
        missing_labels = [label for _, label, present in required_checks if not present]
        missing_keys = [key for key, _, present in required_checks if not present]

        details = {
            "vendor_name": data.vendor_name,
            "invoice_number": data.invoice_number,
            "currency": data.currency,
            "grand_total": str(data.grand_total) if data.grand_total is not None else None,
        }

        if missing_labels:
            details["missing_fields"] = ", ".join(missing_keys)
            return VerificationCheckResult(
                check_name="required_fields",
                status="warning",
                message=f"Missing required field(s): {', '.join(missing_labels)}.",
                details=details,
            )

        return VerificationCheckResult(
            check_name="required_fields",
            status="passed",
            message="All required fields (vendor name, invoice number, currency, grand total) are present.",
            details=details,
        )

    def _check_line_items_subtotal(
        self,
        data: InvoiceExtractedData,
    ) -> VerificationCheckResult:
        if not data.line_items:
            return VerificationCheckResult(
                check_name="line_items_subtotal",
                status="skipped",
                message="Skipped line-item sum check because no line items were extracted.",
                details={
                    "subtotal": str(data.subtotal) if data.subtotal is not None else None,
                },
            )

        if data.subtotal is None:
            return VerificationCheckResult(
                check_name="line_items_subtotal",
                status="skipped",
                message="Skipped line-item sum check because invoice subtotal is missing (missing subtotal is not assumed to be zero).",
                details={
                    "line_item_count": str(len(data.line_items)),
                    "subtotal": None,
                },
            )

        missing_amounts = sum(1 for item in data.line_items if item.amount is None)
        if missing_amounts > 0:
            return VerificationCheckResult(
                check_name="line_items_subtotal",
                status="warning",
                message=f"Cannot verify line-item sum because {missing_amounts} line item(s) are missing an amount.",
                details={
                    "line_item_count": str(len(data.line_items)),
                    "items_missing_amount": str(missing_amounts),
                    "subtotal": str(data.subtotal),
                },
            )

        line_sum = sum(
            (item.amount for item in data.line_items if item.amount is not None),
            Decimal("0"),
        )
        difference = abs(line_sum - data.subtotal)
        details = {
            "line_items_sum": str(line_sum),
            "subtotal": str(data.subtotal),
            "difference": str(difference),
            "tolerance": str(self._tolerance),
        }

        if difference <= self._tolerance:
            return VerificationCheckResult(
                check_name="line_items_subtotal",
                status="passed",
                message=f"Line-item amounts sum ({line_sum}) matches subtotal ({data.subtotal}) within tolerance ({self._tolerance}).",
                details=details,
            )

        return VerificationCheckResult(
            check_name="line_items_subtotal",
            status="failed",
            message=f"Line-item sum mismatch: line items total {line_sum}, but subtotal is {data.subtotal} (difference {difference}).",
            details=details,
        )

    def _check_grand_total(
        self,
        data: InvoiceExtractedData,
    ) -> VerificationCheckResult:
        missing_required: list[str] = []
        if data.subtotal is None:
            missing_required.append("subtotal")
        if data.tax_amount is None:
            missing_required.append("tax amount")
        if data.grand_total is None:
            missing_required.append("grand total")

        if missing_required:
            return VerificationCheckResult(
                check_name="grand_total_calculation",
                status="skipped",
                message=(
                    "Skipped grand total calculation because required component(s) are missing: "
                    f"{', '.join(missing_required)} (missing components are not assumed to be zero)."
                ),
                details={
                    "subtotal": str(data.subtotal) if data.subtotal is not None else None,
                    "tax_amount": str(data.tax_amount) if data.tax_amount is not None else None,
                    "shipping_amount": (
                        str(data.shipping_amount) if data.shipping_amount is not None else None
                    ),
                    "discount_amount": (
                        str(data.discount_amount) if data.discount_amount is not None else None
                    ),
                    "grand_total": str(data.grand_total) if data.grand_total is not None else None,
                },
            )

        assert data.subtotal is not None
        assert data.tax_amount is not None
        assert data.grand_total is not None

        shipping = data.shipping_amount if data.shipping_amount is not None else Decimal("0")
        discount = data.discount_amount if data.discount_amount is not None else Decimal("0")
        expected_total = data.subtotal + data.tax_amount + shipping - discount
        difference = abs(expected_total - data.grand_total)

        details = {
            "subtotal": str(data.subtotal),
            "tax_amount": str(data.tax_amount),
            "shipping_amount": str(shipping),
            "discount_amount": str(discount),
            "expected_grand_total": str(expected_total),
            "grand_total": str(data.grand_total),
            "difference": str(difference),
            "tolerance": str(self._tolerance),
        }

        if difference <= self._tolerance:
            return VerificationCheckResult(
                check_name="grand_total_calculation",
                status="passed",
                message=f"Calculated total ({expected_total}) matches grand total ({data.grand_total}) within tolerance ({self._tolerance}).",
                details=details,
            )

        return VerificationCheckResult(
            check_name="grand_total_calculation",
            status="failed",
            message=(
                f"Grand total mismatch: subtotal ({data.subtotal}) + tax ({data.tax_amount}) + "
                f"shipping ({shipping}) - discount ({discount}) = {expected_total}, "
                f"but grand total is {data.grand_total} (difference {difference})."
            ),
            details=details,
        )

    def _check_dates(
        self,
        data: InvoiceExtractedData,
        today: date,
    ) -> VerificationCheckResult:
        details = {
            "invoice_date": data.invoice_date.isoformat() if data.invoice_date else None,
            "due_date": data.due_date.isoformat() if data.due_date else None,
            "reference_date": today.isoformat(),
        }

        if data.invoice_date is None and data.due_date is None:
            return VerificationCheckResult(
                check_name="date_validation",
                status="skipped",
                message="Skipped date validation because neither invoice date nor due date was extracted.",
                details=details,
            )

        issues: list[str] = []
        if data.invoice_date is not None and data.invoice_date > today:
            issues.append(
                f"Invoice date ({data.invoice_date.isoformat()}) is in the future compared to {today.isoformat()}."
            )

        if (
            data.invoice_date is not None
            and data.due_date is not None
            and data.due_date < data.invoice_date
        ):
            issues.append(
                f"Due date ({data.due_date.isoformat()}) is earlier than invoice date ({data.invoice_date.isoformat()})."
            )

        if issues:
            return VerificationCheckResult(
                check_name="date_validation",
                status="warning",
                message=" ".join(issues),
                details=details,
            )

        return VerificationCheckResult(
            check_name="date_validation",
            status="passed",
            message="Invoice and due dates are valid.",
            details=details,
        )

    def _check_duplicates(
        self,
        current_invoice_id: str,
        data: InvoiceExtractedData,
        existing_invoices: list[InvoiceRecord],
        get_data_extraction: Callable[[str], InvoiceDataExtractionResponse | None],
    ) -> tuple[VerificationCheckResult, list[DuplicateMatch]]:
        norm_vendor = normalize_vendor_name(data.vendor_name)
        norm_invoice_num = normalize_invoice_number(data.invoice_number)

        details = {
            "normalized_vendor": norm_vendor or None,
            "normalized_invoice_number": norm_invoice_num or None,
        }

        if not norm_vendor or not norm_invoice_num:
            return (
                VerificationCheckResult(
                    check_name="duplicate_detection",
                    status="skipped",
                    message="Skipped duplicate detection because vendor name or invoice number is missing.",
                    details=details,
                ),
                [],
            )

        matches: list[DuplicateMatch] = []
        for other_record in existing_invoices:
            if other_record.id == current_invoice_id:
                continue

            other_extraction = get_data_extraction(other_record.id)
            if other_extraction is None:
                continue

            other_data = other_extraction.data
            other_norm_vendor = normalize_vendor_name(other_data.vendor_name)
            other_norm_inv_num = normalize_invoice_number(other_data.invoice_number)

            if not other_norm_vendor or not other_norm_inv_num:
                continue

            vendor_match = match_vendor_similarity(norm_vendor, other_norm_vendor)
            if vendor_match is not None and other_norm_inv_num == norm_invoice_num:
                amount_matches = (
                    data.grand_total is not None
                    and other_data.grand_total is not None
                    and abs(data.grand_total - other_data.grand_total) <= self._tolerance
                )
                date_matches = (
                    data.invoice_date is not None
                    and other_data.invoice_date is not None
                    and data.invoice_date == other_data.invoice_date
                )

                if vendor_match == "exact":
                    reasons = ["Matching normalized vendor name and invoice number"]
                else:
                    reasons = ["Similar vendor name and matching invoice number"]

                if amount_matches:
                    reasons.append("matching grand total")
                elif data.grand_total is not None and other_data.grand_total is not None:
                    reasons.append("differing grand total")

                if date_matches:
                    reasons.append("matching invoice date")

                matches.append(
                    DuplicateMatch(
                        invoice_id=other_record.id,
                        original_filename=other_record.original_filename,
                        vendor_name=other_data.vendor_name,
                        invoice_number=other_data.invoice_number,
                        invoice_date=other_data.invoice_date,
                        grand_total=other_data.grand_total,
                        currency=other_data.currency,
                        amount_matches=amount_matches,
                        date_matches=date_matches,
                        match_reason="; ".join(reasons) + ".",
                    )
                )

        if matches:
            return (
                VerificationCheckResult(
                    check_name="duplicate_detection",
                    status="failed",
                    message=f"Found {len(matches)} potential duplicate invoice(s) with matching vendor name and invoice number.",
                    details={
                        **details,
                        "match_count": str(len(matches)),
                    },
                ),
                matches,
            )

        return (
            VerificationCheckResult(
                check_name="duplicate_detection",
                status="passed",
                message="No duplicate invoices found with matching vendor name and invoice number.",
                details=details,
            ),
            [],
        )
