"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { StatusBadge } from "@/components/StatusBadge";
import {
  approveInvoice,
  extractInvoiceData,
  extractInvoiceText,
  fetchExtractionState,
  fetchInvoiceById,
  getInvoiceFileUrl,
  NETWORK_ERROR_MESSAGE,
  rejectInvoice,
  resolveInvoiceDuplicate,
  updateInvoiceData,
  verifyInvoice,
  type CheckStatus,
  type DuplicateResolutionDecision,
  type FieldEvidence,
  type InvoiceDataExtractionResponse,
  type InvoiceExtractedData,
  type InvoiceRecord,
  type InvoiceReviewResponse,
  type InvoiceTextExtractionResponse,
  type InvoiceVerificationResponse,
} from "@/lib/api";
import { formatDateTime, formatFileSize } from "@/lib/format";

const METHOD_LABELS: Record<string, string> = {
  pdf_text: "PDF Selectable Text (pdf_text)",
  ocr: "PDF Page OCR (ocr)",
  mixed: "Mixed PDF Text + OCR (mixed)",
  image_ocr: "Image OCR (image_ocr)",
};

const CHECK_LABELS: Record<string, string> = {
  required_fields: "Required Fields",
  line_items_subtotal: "Line Items vs. Subtotal",
  grand_total_calculation: "Grand Total Calculation",
  date_validation: "Date Validation",
  duplicate_detection: "Duplicate Detection",
};

const CHECK_BADGE_STYLES: Record<CheckStatus, string> = {
  passed: "border-emerald-200 bg-emerald-50 text-emerald-800",
  failed: "border-rose-200 bg-rose-50 text-rose-800",
  warning: "border-amber-200 bg-amber-50 text-amber-800",
  skipped: "border-slate-200 bg-slate-100 text-slate-700",
};

const DUPLICATE_DECISION_LABELS: Record<DuplicateResolutionDecision, string> = {
  not_a_duplicate: "Not a duplicate (distinct transaction)",
  legitimate_reissue: "Legitimate reissue / separate billing cycle",
  other_verified: "Confirmed valid with supplier",
};

interface EditableLineItem {
  description: string;
  quantity: string;
  unit_price: string;
  tax_rate: string;
  amount: string;
}

interface EditableFormState {
  vendor_name: string;
  vendor_address: string;
  vendor_tax_id: string;
  invoice_number: string;
  invoice_date: string;
  due_date: string;
  currency: string;
  purchase_order_number: string;
  subtotal: string;
  tax_amount: string;
  discount_amount: string;
  shipping_amount: string;
  grand_total: string;
  line_items: EditableLineItem[];
}

interface DetailState {
  invoice: InvoiceRecord | null;
  loading: boolean;
  error: string | null;
}

interface LoadedInvoicePayload {
  detail: Omit<DetailState, "loading">;
  textExtraction: InvoiceTextExtractionResponse | null;
  dataExtraction: InvoiceDataExtractionResponse | null;
  verification: InvoiceVerificationResponse | null;
  review: InvoiceReviewResponse | null;
}

function emptyFormState(): EditableFormState {
  return {
    vendor_name: "",
    vendor_address: "",
    vendor_tax_id: "",
    invoice_number: "",
    invoice_date: "",
    due_date: "",
    currency: "",
    purchase_order_number: "",
    subtotal: "",
    tax_amount: "",
    discount_amount: "",
    shipping_amount: "",
    grand_total: "",
    line_items: [],
  };
}

function toStringValue(value: string | number | null | undefined): string {
  if (value === null || value === undefined) return "";
  return String(value);
}

function toFormState(data: InvoiceExtractedData | null): EditableFormState {
  if (!data) return emptyFormState();
  return {
    vendor_name: toStringValue(data.vendor_name),
    vendor_address: toStringValue(data.vendor_address),
    vendor_tax_id: toStringValue(data.vendor_tax_id),
    invoice_number: toStringValue(data.invoice_number),
    invoice_date: toStringValue(data.invoice_date),
    due_date: toStringValue(data.due_date),
    currency: toStringValue(data.currency),
    purchase_order_number: toStringValue(data.purchase_order_number),
    subtotal: toStringValue(data.subtotal),
    tax_amount: toStringValue(data.tax_amount),
    discount_amount: toStringValue(data.discount_amount),
    shipping_amount: toStringValue(data.shipping_amount),
    grand_total: toStringValue(data.grand_total),
    line_items: data.line_items.map((item) => ({
      description: toStringValue(item.description),
      quantity: toStringValue(item.quantity),
      unit_price: toStringValue(item.unit_price),
      tax_rate: toStringValue(item.tax_rate),
      amount: toStringValue(item.amount),
    })),
  };
}

function cleanInput(value: string): string | null {
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

function toExtractedPayload(form: EditableFormState): InvoiceExtractedData {
  return {
    vendor_name: cleanInput(form.vendor_name),
    vendor_address: cleanInput(form.vendor_address),
    vendor_tax_id: cleanInput(form.vendor_tax_id),
    invoice_number: cleanInput(form.invoice_number),
    invoice_date: cleanInput(form.invoice_date),
    due_date: cleanInput(form.due_date),
    currency: cleanInput(form.currency),
    purchase_order_number: cleanInput(form.purchase_order_number),
    subtotal: cleanInput(form.subtotal),
    tax_amount: cleanInput(form.tax_amount),
    discount_amount: cleanInput(form.discount_amount),
    shipping_amount: cleanInput(form.shipping_amount),
    grand_total: cleanInput(form.grand_total),
    line_items: form.line_items.map((item) => ({
      description: cleanInput(item.description),
      quantity: cleanInput(item.quantity),
      unit_price: cleanInput(item.unit_price),
      tax_rate: cleanInput(item.tax_rate),
      amount: cleanInput(item.amount),
    })),
  };
}

function formatMoneyValue(
  value: string | number | null,
  currency: string | null,
): string | null {
  if (value === null || value === undefined || value === "") {
    return null;
  }
  const formatted = String(value);
  return currency ? `${currency} ${formatted}` : formatted;
}

function buildEvidenceLookup(
  evidence: FieldEvidence[],
): Record<string, string> {
  const map: Record<string, string> = {};
  for (const item of evidence) {
    if (item.field_name && item.snippet && !map[item.field_name]) {
      map[item.field_name] = item.snippet;
    }
  }
  return map;
}

type EvidenceTone = "ok" | "warning" | "edited";

interface FieldEvidenceStatus {
  tone: EvidenceTone;
  label: string;
  snippet?: string;
}

function getFieldEvidenceStatus(
  fieldName: keyof Omit<EditableFormState, "line_items">,
  currentValue: string,
  savedData: InvoiceExtractedData | null,
  evidenceByField: Record<string, string>,
  combinedText: string,
  review: InvoiceReviewResponse | null,
): FieldEvidenceStatus {
  const snippet = evidenceByField[fieldName];
  const trimmed = currentValue.trim();

  if (!trimmed) {
    return {
      tone: "warning",
      label: "Missing value",
      snippet,
    };
  }

  const savedValue = savedData ? toStringValue(savedData[fieldName]).trim() : "";
  const isDirtyField = savedData !== null && trimmed !== savedValue;
  const wasEdited = Boolean(review?.edited_fields.includes(fieldName));

  if (isDirtyField || wasEdited) {
    return {
      tone: "edited",
      label: "Edited — verify against document",
      snippet,
    };
  }

  if (!snippet) {
    return {
      tone: "warning",
      label: "Missing evidence snippet",
    };
  }

  if (
    combinedText &&
    !combinedText.toLowerCase().includes(snippet.toLowerCase())
  ) {
    return {
      tone: "warning",
      label: "Uncertain evidence (not matched in text)",
      snippet,
    };
  }

  return {
    tone: "ok",
    label: "Evidence verified in text",
    snippet,
  };
}

async function loadInvoicePageData(
  invoiceId: string,
  signal?: AbortSignal,
): Promise<LoadedInvoicePayload | null> {
  try {
    const [invoice, savedState] = await Promise.all([
      fetchInvoiceById(invoiceId, signal),
      fetchExtractionState(invoiceId, signal).catch(() => null),
    ]);
    return {
      detail: { invoice, error: null },
      textExtraction: savedState?.text_extraction ?? null,
      dataExtraction: savedState?.data_extraction ?? null,
      verification: savedState?.verification ?? null,
      review: savedState?.review ?? null,
    };
  } catch (error) {
    if (signal?.aborted) return null;
    return {
      detail: {
        invoice: null,
        error: error instanceof Error ? error.message : NETWORK_ERROR_MESSAGE,
      },
      textExtraction: null,
      dataExtraction: null,
      verification: null,
      review: null,
    };
  }
}

function ReviewInputField({
  id,
  label,
  value,
  onChange,
  evidenceStatus,
  type = "text",
  placeholder,
  mono = false,
  disabled = false,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  evidenceStatus: FieldEvidenceStatus | null;
  type?: "text" | "date";
  placeholder?: string;
  mono?: boolean;
  disabled?: boolean;
}) {
  const borderClass =
    evidenceStatus?.tone === "warning"
      ? "border-amber-400 bg-amber-50/40"
      : evidenceStatus?.tone === "edited"
        ? "border-blue-400 bg-blue-50/30"
        : "border-slate-300 bg-white";

  const badgeClass =
    evidenceStatus?.tone === "warning"
      ? "text-amber-800"
      : evidenceStatus?.tone === "edited"
        ? "text-blue-800"
        : "text-emerald-700";

  return (
    <div className="space-y-1">
      <div className="flex flex-wrap items-center justify-between gap-1">
        <label
          htmlFor={id}
          className="text-xs font-medium uppercase tracking-wide text-slate-600"
        >
          {label}
        </label>
        {evidenceStatus && (
          <span className={`text-[11px] font-medium ${badgeClass}`}>
            {evidenceStatus.label}
          </span>
        )}
      </div>

      <input
        id={id}
        type={type}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={placeholder}
        disabled={disabled}
        className={`w-full rounded-md border px-2.5 py-1.5 text-sm text-slate-900 focus:border-blue-600 focus:outline-none disabled:bg-slate-100 ${borderClass} ${mono ? "font-mono" : ""}`}
      />

      {evidenceStatus?.snippet && (
        <p className="border-l-2 border-slate-300 pl-2 text-xs text-slate-600">
          Evidence: &ldquo;{evidenceStatus.snippet}&rdquo;
        </p>
      )}
    </div>
  );
}

export default function InvoiceDetailPage() {
  const params = useParams<{ id: string }>();
  const invoiceId = typeof params?.id === "string" ? params.id : "";

  const [detailState, setDetailState] = useState<DetailState>({
    invoice: null,
    loading: true,
    error: null,
  });

  const [isExtracting, setIsExtracting] = useState(false);
  const [extraction, setExtraction] =
    useState<InvoiceTextExtractionResponse | null>(null);
  const [extractionError, setExtractionError] = useState<string | null>(null);
  const [copyStatus, setCopyStatus] = useState<"idle" | "copied" | "failed">(
    "idle",
  );

  const [isExtractingData, setIsExtractingData] = useState(false);
  const [dataExtraction, setDataExtraction] =
    useState<InvoiceDataExtractionResponse | null>(null);
  const [dataExtractionError, setDataExtractionError] = useState<string | null>(
    null,
  );

  const [isVerifying, setIsVerifying] = useState(false);
  const [verification, setVerification] =
    useState<InvoiceVerificationResponse | null>(null);
  const [verificationError, setVerificationError] = useState<string | null>(
    null,
  );

  const [review, setReview] = useState<InvoiceReviewResponse | null>(null);
  const [form, setForm] = useState<EditableFormState>(() => emptyFormState());
  const [isSavingEdits, setIsSavingEdits] = useState(false);
  const [saveMessage, setSaveMessage] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);

  const [duplicateDecision, setDuplicateDecision] =
    useState<DuplicateResolutionDecision>("not_a_duplicate");
  const [duplicateReason, setDuplicateReason] = useState("");
  const [isResolvingDuplicate, setIsResolvingDuplicate] = useState(false);
  const [duplicateError, setDuplicateError] = useState<string | null>(null);

  const [approvalNote, setApprovalNote] = useState("");
  const [rejectionReason, setRejectionReason] = useState("");
  const [isSubmittingDecision, setIsSubmittingDecision] = useState(false);
  const [decisionMessage, setDecisionMessage] = useState<string | null>(null);
  const [decisionError, setDecisionError] = useState<string | null>(null);

  useEffect(() => {
    if (!invoiceId) return;
    const controller = new AbortController();
    void loadInvoicePageData(invoiceId, controller.signal).then((result) => {
      if (!result) return;
      setDetailState({ ...result.detail, loading: false });
      setExtraction(result.textExtraction);
      setDataExtraction(result.dataExtraction);
      setVerification(result.verification);
      setReview(result.review);
      setForm(toFormState(result.dataExtraction?.data ?? null));
    });
    return () => controller.abort();
  }, [invoiceId]);

  const handleReloadInvoice = () => {
    if (!invoiceId) return;
    setDetailState((prev) => ({ ...prev, loading: true, error: null }));
    void loadInvoicePageData(invoiceId).then((result) => {
      if (!result) return;
      setDetailState({ ...result.detail, loading: false });
      setExtraction(result.textExtraction);
      setDataExtraction(result.dataExtraction);
      setVerification(result.verification);
      setReview(result.review);
      setForm(toFormState(result.dataExtraction?.data ?? null));
    });
  };

  const handleExtractText = async () => {
    if (!invoiceId || isExtracting) return;
    setIsExtracting(true);
    setExtractionError(null);
    setCopyStatus("idle");

    try {
      const result = await extractInvoiceText(invoiceId);
      setExtraction(result);
    } catch (error) {
      setExtractionError(
        error instanceof Error ? error.message : NETWORK_ERROR_MESSAGE,
      );
    } finally {
      setIsExtracting(false);
    }
  };

  const handleExtractData = async () => {
    if (!invoiceId || isExtractingData) return;
    setIsExtractingData(true);
    setDataExtractionError(null);
    setSaveMessage(null);
    setSaveError(null);

    try {
      const result = await extractInvoiceData(invoiceId);
      setDataExtraction(result);
      setForm(toFormState(result.data));
      const [refreshed, state] = await Promise.all([
        fetchInvoiceById(invoiceId).catch(() => null),
        fetchExtractionState(invoiceId).catch(() => null),
      ]);
      if (refreshed) {
        setDetailState((prev) => ({ ...prev, invoice: refreshed }));
      }
      if (state) {
        setReview(state.review);
      }
    } catch (error) {
      setDataExtractionError(
        error instanceof Error ? error.message : NETWORK_ERROR_MESSAGE,
      );
    } finally {
      setIsExtractingData(false);
    }
  };

  const handleVerifyInvoice = async () => {
    if (!invoiceId || isVerifying) return;
    setIsVerifying(true);
    setVerificationError(null);

    try {
      const result = await verifyInvoice(invoiceId);
      setVerification(result);
      const [refreshed, state] = await Promise.all([
        fetchInvoiceById(invoiceId).catch(() => null),
        fetchExtractionState(invoiceId).catch(() => null),
      ]);
      if (refreshed) {
        setDetailState((prev) => ({ ...prev, invoice: refreshed }));
      }
      if (state) {
        setReview(state.review);
      }
    } catch (error) {
      setVerificationError(
        error instanceof Error ? error.message : NETWORK_ERROR_MESSAGE,
      );
    } finally {
      setIsVerifying(false);
    }
  };

  const handleSaveChanges = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!invoiceId || !dataExtraction || isSavingEdits) return;

    setIsSavingEdits(true);
    setSaveMessage(null);
    setSaveError(null);
    setDecisionMessage(null);
    setDecisionError(null);

    try {
      const payload = toExtractedPayload(form);
      const result = await updateInvoiceData(invoiceId, payload);
      setDetailState((prev) => ({ ...prev, invoice: result.invoice }));
      setDataExtraction(result.data_extraction);
      setVerification(result.verification);
      setReview(result.review);
      setForm(toFormState(result.data_extraction.data));
      setSaveMessage(
        `Changes saved and verification re-run (${result.verification.verification_status}).`,
      );
    } catch (error) {
      setSaveError(
        error instanceof Error ? error.message : NETWORK_ERROR_MESSAGE,
      );
    } finally {
      setIsSavingEdits(false);
    }
  };

  const handleResolveDuplicate = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!invoiceId || isResolvingDuplicate) return;

    if (!duplicateReason.trim()) {
      setDuplicateError(
        "Please enter a justification reason before resolving the duplicate flag.",
      );
      return;
    }

    setIsResolvingDuplicate(true);
    setDuplicateError(null);
    setDecisionMessage(null);
    setDecisionError(null);

    try {
      const result = await resolveInvoiceDuplicate(invoiceId, {
        decision: duplicateDecision,
        reason: duplicateReason.trim(),
      });
      setDetailState((prev) => ({ ...prev, invoice: result.invoice }));
      setReview(result.review);
      setDuplicateReason("");
    } catch (error) {
      setDuplicateError(
        error instanceof Error ? error.message : NETWORK_ERROR_MESSAGE,
      );
    } finally {
      setIsResolvingDuplicate(false);
    }
  };

  const handleApproveInvoice = async () => {
    if (!invoiceId || isSubmittingDecision) return;
    setIsSubmittingDecision(true);
    setDecisionMessage(null);
    setDecisionError(null);

    try {
      const result = await approveInvoice(invoiceId, approvalNote);
      setDetailState((prev) => ({ ...prev, invoice: result.invoice }));
      setReview(result.review);
      setApprovalNote("");
      setDecisionMessage("Invoice approved and recorded.");
    } catch (error) {
      setDecisionError(
        error instanceof Error ? error.message : NETWORK_ERROR_MESSAGE,
      );
    } finally {
      setIsSubmittingDecision(false);
    }
  };

  const handleRejectInvoice = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!invoiceId || isSubmittingDecision) return;

    if (!rejectionReason.trim()) {
      setDecisionError("A rejection reason is required before rejecting an invoice.");
      return;
    }

    setIsSubmittingDecision(true);
    setDecisionMessage(null);
    setDecisionError(null);

    try {
      const result = await rejectInvoice(invoiceId, rejectionReason.trim());
      setDetailState((prev) => ({ ...prev, invoice: result.invoice }));
      setReview(result.review);
      setRejectionReason("");
      setDecisionMessage("Invoice rejected and reason recorded.");
    } catch (error) {
      setDecisionError(
        error instanceof Error ? error.message : NETWORK_ERROR_MESSAGE,
      );
    } finally {
      setIsSubmittingDecision(false);
    }
  };

  const handleCopyText = async () => {
    if (!extraction?.combined_text) return;
    try {
      await navigator.clipboard.writeText(extraction.combined_text);
      setCopyStatus("copied");
      setTimeout(() => setCopyStatus("idle"), 2000);
    } catch {
      setCopyStatus("failed");
    }
  };

  const updateFormField = (
    field: keyof Omit<EditableFormState, "line_items">,
    value: string,
  ) => {
    setForm((prev) => ({ ...prev, [field]: value }));
    setSaveMessage(null);
    setSaveError(null);
  };

  const updateLineItem = (
    index: number,
    field: keyof EditableLineItem,
    value: string,
  ) => {
    setForm((prev) => ({
      ...prev,
      line_items: prev.line_items.map((item, idx) =>
        idx === index ? { ...item, [field]: value } : item,
      ),
    }));
    setSaveMessage(null);
    setSaveError(null);
  };

  const addLineItem = () => {
    setForm((prev) => ({
      ...prev,
      line_items: [
        ...prev.line_items,
        { description: "", quantity: "", unit_price: "", tax_rate: "", amount: "" },
      ],
    }));
    setSaveMessage(null);
    setSaveError(null);
  };

  const removeLineItem = (index: number) => {
    setForm((prev) => ({
      ...prev,
      line_items: prev.line_items.filter((_, idx) => idx !== index),
    }));
    setSaveMessage(null);
    setSaveError(null);
  };

  if (detailState.loading) {
    return (
      <div className="space-y-4">
        <Link
          href="/invoices"
          className="text-sm font-medium text-blue-700 hover:text-blue-900"
        >
          &larr; Back to Invoice History
        </Link>
        <div className="rounded-lg border border-slate-200 bg-white p-6 text-sm text-slate-600">
          Loading invoice details...
        </div>
      </div>
    );
  }

  if (detailState.error || !detailState.invoice) {
    return (
      <div className="space-y-4">
        <Link
          href="/invoices"
          className="text-sm font-medium text-blue-700 hover:text-blue-900"
        >
          &larr; Back to Invoice History
        </Link>
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
        >
          <span>{detailState.error ?? "Invoice not found."}</span>
          <button
            type="button"
            onClick={handleReloadInvoice}
            className="rounded border border-rose-300 bg-white px-3 py-1 text-xs font-medium text-rose-800 hover:bg-rose-100"
          >
            Retry
          </button>
        </div>
      </div>
    );
  }

  const invoice = detailState.invoice;
  const fileUrl = getInvoiceFileUrl(invoice.id);
  const isPdf = invoice.file_type.toUpperCase() === "PDF";
  const hasUsableText = Boolean(extraction && extraction.combined_text.trim());
  const hasExtractedData = Boolean(dataExtraction);
  const anyJobRunning =
    isExtracting ||
    isExtractingData ||
    isVerifying ||
    isSavingEdits ||
    isResolvingDuplicate ||
    isSubmittingDecision;

  const isDirty = Boolean(
    dataExtraction &&
      JSON.stringify(toExtractedPayload(form)) !==
        JSON.stringify(toExtractedPayload(toFormState(dataExtraction.data))),
  );

  const verificationStale = Boolean(
    verification &&
      dataExtraction &&
      new Date(dataExtraction.extracted_at).getTime() >
        new Date(verification.verified_at).getTime(),
  );

  const evidenceByField = dataExtraction
    ? buildEvidenceLookup(dataExtraction.evidence)
    : {};
  const combinedText = extraction?.combined_text ?? "";

  const orderedChecks = verification
    ? verification.all_checks.length > 0
      ? verification.all_checks
      : [
          ...verification.checks_failed,
          ...verification.warnings,
          ...verification.checks_passed,
          ...verification.checks_skipped,
        ]
    : [];

  const duplicateMatchIds = new Set(
    verification?.duplicate_matches.map((m) => m.invoice_id) ?? [],
  );
  const resolvedDuplicateIds = new Set(
    review?.duplicate_resolution?.matched_invoice_ids ?? [],
  );
  const duplicateResolvedForCurrentMatches = Boolean(
    verification &&
      verification.duplicate_matches.length > 0 &&
      review?.duplicate_resolution?.resolved &&
      Array.from(duplicateMatchIds).every((id) => resolvedDuplicateIds.has(id)),
  );

  const approvalBlockers: string[] = [];
  if (!hasExtractedData) {
    approvalBlockers.push("Structured invoice data has not been extracted yet.");
  }
  if (isDirty) {
    approvalBlockers.push("Save your edited fields before approving.");
  }
  if (!verification) {
    approvalBlockers.push("Run verification checks before approving.");
  } else {
    if (verificationStale) {
      approvalBlockers.push(
        "Extracted data changed since last verification; re-verify first.",
      );
    }
    const nonDuplicateFailures = verification.checks_failed.filter(
      (check) => check.check_name !== "duplicate_detection",
    );
    for (const check of [...nonDuplicateFailures, ...verification.warnings]) {
      approvalBlockers.push(check.message);
    }
    if (
      verification.duplicate_matches.length > 0 &&
      !duplicateResolvedForCurrentMatches
    ) {
      approvalBlockers.push(
        "Potential duplicate matches must be explicitly resolved with a recorded reason before approval.",
      );
    }
  }

  const canApprove = approvalBlockers.length === 0 && !anyJobRunning;

  return (
    <div className="space-y-6">
      {/* Header bar */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="space-y-1">
          <Link
            href="/invoices"
            className="text-xs font-medium text-blue-700 hover:text-blue-900"
          >
            &larr; Back to Invoice History
          </Link>
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-2xl font-semibold text-slate-900">
              {invoice.original_filename}
            </h1>
            <StatusBadge status={invoice.status} />
            {verification && (
              <StatusBadge status={verification.verification_status} />
            )}
          </div>
          <p className="text-xs text-slate-500">
            ID: <span className="font-mono">{invoice.id}</span> &middot;{" "}
            {invoice.file_type} ({formatFileSize(invoice.file_size)}) &middot;
            Uploaded {formatDateTime(invoice.uploaded_at)}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => void handleExtractText()}
            disabled={anyJobRunning}
            className="rounded-md border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {isExtracting
              ? "Extracting Text..."
              : extraction
                ? "Re-extract Text"
                : "Extract Text"}
          </button>
          <button
            type="button"
            onClick={() => void handleExtractData()}
            disabled={!hasUsableText || anyJobRunning}
            className="rounded-md border border-blue-700 bg-white px-3.5 py-2 text-sm font-medium text-blue-700 hover:bg-blue-50 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {isExtractingData
              ? "Extracting Data..."
              : dataExtraction
                ? "Re-extract Data"
                : "Extract Invoice Data"}
          </button>
          <button
            type="button"
            onClick={() => void handleVerifyInvoice()}
            disabled={!hasExtractedData || anyJobRunning}
            className="rounded-md bg-blue-700 px-4 py-2 text-sm font-medium text-white hover:bg-blue-800 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {isVerifying
              ? "Verifying..."
              : verification
                ? "Re-verify"
                : "Verify Invoice"}
          </button>
        </div>
      </div>

      {/* Two-Column Review Workspace */}
      <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-12">
        {/* LEFT COLUMN: Original Document Preview + Extracted Text */}
        <div className="space-y-6 lg:sticky lg:top-4 lg:col-span-5">
          <section className="space-y-3 rounded-lg border border-slate-200 bg-white p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-base font-semibold text-slate-900">
                  Original Document
                </h2>
                <p className="text-xs text-slate-500">
                  {invoice.content_type} &middot; Original file preserved read-only
                </p>
              </div>
              <a
                href={fileUrl}
                target="_blank"
                rel="noreferrer"
                className="rounded border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                Open in new tab
              </a>
            </div>

            {isPdf ? (
              <div className="space-y-2">
                <iframe
                  src={fileUrl}
                  title={`Preview of ${invoice.original_filename}`}
                  className="h-[640px] w-full rounded border border-slate-200 bg-slate-100"
                />
                <p className="text-[11px] text-slate-500">
                  If the PDF preview does not display in your browser, use{" "}
                  <a
                    href={fileUrl}
                    target="_blank"
                    rel="noreferrer"
                    className="font-medium text-blue-700 underline"
                  >
                    Open in new tab
                  </a>
                  .
                </p>
              </div>
            ) : (
              <div className="overflow-auto rounded border border-slate-200 bg-slate-100 p-2">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  src={fileUrl}
                  alt={invoice.original_filename}
                  className="mx-auto max-h-[640px] w-auto object-contain"
                />
              </div>
            )}
          </section>

          <section className="space-y-3 rounded-lg border border-slate-200 bg-white p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-base font-semibold text-slate-900">
                  Extracted Text (OCR / PDF)
                </h2>
                {extraction && (
                  <p className="text-xs text-slate-500">
                    {METHOD_LABELS[extraction.extraction_method] ??
                      extraction.extraction_method}{" "}
                    &middot; {extraction.page_count} page(s)
                  </p>
                )}
              </div>
              {extraction && (
                <button
                  type="button"
                  onClick={() => void handleCopyText()}
                  disabled={!extraction.combined_text}
                  className="rounded border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                >
                  {copyStatus === "copied"
                    ? "Copied!"
                    : copyStatus === "failed"
                      ? "Copy Failed"
                      : "Copy Text"}
                </button>
              )}
            </div>

            {extractionError && (
              <div
                role="alert"
                className="rounded border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800"
              >
                {extractionError}
              </div>
            )}

            {!extraction && !extractionError && (
              <p className="rounded border border-dashed border-slate-300 bg-slate-50 px-3 py-4 text-center text-xs text-slate-600">
                Click <span className="font-medium">Extract Text</span> above to
                inspect raw text or OCR output.
              </p>
            )}

            {extraction && (
              <div className="max-h-72 space-y-2 overflow-y-auto">
                {extraction.pages.map((page) => (
                  <div
                    key={page.page_number}
                    className="rounded border border-slate-200"
                  >
                    <div className="border-b border-slate-200 bg-slate-50 px-3 py-1 text-[11px] font-semibold text-slate-700">
                      Page {page.page_number}
                    </div>
                    <div className="p-3">
                      {page.extracted_text ? (
                        <pre className="whitespace-pre-wrap break-words font-mono text-xs leading-relaxed text-slate-800">
                          {page.extracted_text}
                        </pre>
                      ) : (
                        <p className="text-xs italic text-slate-500">
                          No readable text extracted on this page.
                        </p>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>

        {/* RIGHT COLUMN: Verification, Editable Fields, and Approval/Rejection */}
        <div className="space-y-6 lg:col-span-7">
          {/* Verification Status & Warnings */}
          <section className="space-y-4 rounded-lg border border-slate-200 bg-white p-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-base font-semibold text-slate-900">
                  Verification Status
                </h2>
                <p className="text-xs text-slate-500">
                  Deterministic Python checks on extracted/edited values.
                </p>
              </div>
              {verification && (
                <StatusBadge status={verification.verification_status} />
              )}
            </div>

            {verificationError && (
              <div
                role="alert"
                className="rounded border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800"
              >
                {verificationError}
              </div>
            )}

            {verificationStale && (
              <div
                role="status"
                className="flex flex-wrap items-center justify-between gap-2 rounded border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900"
              >
                <span>
                  Data changed after the last verification run. Click Re-verify.
                </span>
                <button
                  type="button"
                  onClick={() => void handleVerifyInvoice()}
                  disabled={anyJobRunning}
                  className="rounded border border-amber-300 bg-white px-2.5 py-1 font-medium text-amber-900 hover:bg-amber-100"
                >
                  Re-verify Now
                </button>
              </div>
            )}

            {!verification && !verificationError && (
              <p className="rounded border border-dashed border-slate-300 bg-slate-50 px-3 py-4 text-center text-xs text-slate-600">
                {hasExtractedData
                  ? "Click Verify Invoice above to run deterministic checks."
                  : "Extract text and structured invoice data first."}
              </p>
            )}

            {verification && (
              <div className="space-y-3">
                {verification.verification_status === "Verified" && (
                  <p className="rounded border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900">
                    Configured checks passed. This does not confirm that the
                    invoice is genuine or authorized — human review is still
                    required.
                  </p>
                )}

                <ul className="space-y-2">
                  {orderedChecks.map((check) => (
                    <li
                      key={check.check_name}
                      className="rounded border border-slate-200 p-3 text-xs"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold text-slate-900">
                          {CHECK_LABELS[check.check_name] ?? check.check_name}
                        </span>
                        <span
                          className={`rounded border px-2 py-0.5 text-[11px] font-medium uppercase ${CHECK_BADGE_STYLES[check.status]}`}
                        >
                          {check.status}
                        </span>
                      </div>
                      <p className="mt-1 text-slate-700">{check.message}</p>
                    </li>
                  ))}
                </ul>

                {/* Potential Duplicate Matches + Explicit Resolution */}
                {verification.duplicate_matches.length > 0 && (
                  <div className="space-y-3 rounded border border-rose-200 bg-rose-50/70 p-4 text-xs">
                    <p className="font-semibold text-rose-900">
                      Potential Duplicate Matches (
                      {verification.duplicate_matches.length})
                    </p>

                    <div className="overflow-x-auto rounded border border-rose-200 bg-white">
                      <table className="w-full border-collapse text-left text-xs">
                        <thead>
                          <tr className="border-b border-rose-200 bg-rose-50 font-semibold text-rose-900">
                            <th className="px-2.5 py-2">Invoice</th>
                            <th className="px-2.5 py-2">Vendor</th>
                            <th className="px-2.5 py-2">Invoice #</th>
                            <th className="px-2.5 py-2">Date</th>
                            <th className="px-2.5 py-2 text-right">Amount</th>
                            <th className="px-2.5 py-2">Reason</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-rose-100">
                          {verification.duplicate_matches.map((match) => (
                            <tr key={match.invoice_id}>
                              <td className="px-2.5 py-2">
                                <Link
                                  href={`/invoices/${match.invoice_id}`}
                                  className="font-medium text-blue-700 underline"
                                >
                                  {match.original_filename ?? match.invoice_id}
                                </Link>
                              </td>
                              <td className="px-2.5 py-2">
                                {match.vendor_name ?? "—"}
                              </td>
                              <td className="px-2.5 py-2 font-mono">
                                {match.invoice_number ?? "—"}
                              </td>
                              <td className="px-2.5 py-2 font-mono">
                                {match.invoice_date ?? "—"}
                              </td>
                              <td className="px-2.5 py-2 text-right font-mono">
                                {formatMoneyValue(
                                  match.grand_total,
                                  match.currency,
                                ) ?? "—"}
                              </td>
                              <td className="px-2.5 py-2 text-slate-600">
                                {match.match_reason}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>

                    {duplicateResolvedForCurrentMatches &&
                    review?.duplicate_resolution ? (
                      <div className="rounded border border-emerald-200 bg-emerald-50 p-3 text-emerald-900">
                        <p className="font-semibold">
                          Duplicate Flag Resolved:{" "}
                          {
                            DUPLICATE_DECISION_LABELS[
                              review.duplicate_resolution.decision
                            ]
                          }
                        </p>
                        <p className="mt-1">
                          Reason: {review.duplicate_resolution.reason}
                        </p>
                        <p className="mt-1 text-[11px] text-emerald-800">
                          Recorded by {review.duplicate_resolution.resolved_by}{" "}
                          on{" "}
                          {formatDateTime(
                            review.duplicate_resolution.resolved_at,
                          )}
                        </p>
                      </div>
                    ) : (
                      <form
                        onSubmit={(e) => void handleResolveDuplicate(e)}
                        className="space-y-2 rounded border border-rose-200 bg-white p-3"
                      >
                        <p className="font-semibold text-slate-900">
                          Resolve Potential Duplicate Flag
                        </p>
                        <p className="text-slate-600">
                          Approval is blocked until you record an explicit
                          review decision or reject the invoice below.
                        </p>
                        <div className="space-y-1">
                          <label
                            htmlFor="dup-decision"
                            className="block font-medium text-slate-700"
                          >
                            Resolution Decision
                          </label>
                          <select
                            id="dup-decision"
                            value={duplicateDecision}
                            onChange={(e) =>
                              setDuplicateDecision(
                                e.target.value as DuplicateResolutionDecision,
                              )
                            }
                            className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
                          >
                            <option value="not_a_duplicate">
                              {DUPLICATE_DECISION_LABELS.not_a_duplicate}
                            </option>
                            <option value="legitimate_reissue">
                              {DUPLICATE_DECISION_LABELS.legitimate_reissue}
                            </option>
                            <option value="other_verified">
                              {DUPLICATE_DECISION_LABELS.other_verified}
                            </option>
                          </select>
                        </div>
                        <div className="space-y-1">
                          <label
                            htmlFor="dup-reason"
                            className="block font-medium text-slate-700"
                          >
                            Justification Reason (required)
                          </label>
                          <textarea
                            id="dup-reason"
                            rows={2}
                            value={duplicateReason}
                            onChange={(e) => setDuplicateReason(e.target.value)}
                            placeholder="Explain why this is not an accidental duplicate payment..."
                            className="w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs text-slate-900"
                          />
                        </div>
                        {duplicateError && (
                          <p className="text-xs text-rose-700">
                            {duplicateError}
                          </p>
                        )}
                        <button
                          type="submit"
                          disabled={anyJobRunning}
                          className="rounded bg-slate-800 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-900 disabled:opacity-50"
                        >
                          {isResolvingDuplicate
                            ? "Recording..."
                            : "Record Duplicate Resolution"}
                        </button>
                      </form>
                    )}
                  </div>
                )}
              </div>
            )}
          </section>

          {/* Editable Extracted Fields Form */}
          <section className="space-y-4 rounded-lg border border-slate-200 bg-white p-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-base font-semibold text-slate-900">
                  Extracted Invoice Fields
                </h2>
                <p className="text-xs text-slate-500">
                  Compare against the document on the left. Fields with missing
                  or uncertain evidence are highlighted in amber.
                </p>
              </div>
              {dataExtraction && (
                <span className="font-mono text-xs text-slate-500">
                  {dataExtraction.model_name}
                </span>
              )}
            </div>

            {dataExtractionError && (
              <div
                role="alert"
                className="rounded border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800"
              >
                {dataExtractionError}
              </div>
            )}

            {dataExtraction && dataExtraction.warnings.length > 0 && (
              <div
                role="alert"
                className="rounded border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900"
              >
                <p className="font-semibold">AI Extraction Warnings</p>
                <ul className="mt-1 list-disc pl-4">
                  {dataExtraction.warnings.map((w, idx) => (
                    <li key={idx}>{w}</li>
                  ))}
                </ul>
              </div>
            )}

            {!dataExtraction ? (
              <p className="rounded border border-dashed border-slate-300 bg-slate-50 px-4 py-6 text-center text-xs text-slate-600">
                Run <span className="font-medium">Extract Text</span> and{" "}
                <span className="font-medium">Extract Invoice Data</span> above
                to populate editable fields.
              </p>
            ) : (
              <form
                onSubmit={(e) => void handleSaveChanges(e)}
                className="space-y-5"
              >
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                  <ReviewInputField
                    id="vendor_name"
                    label="Vendor Name"
                    value={form.vendor_name}
                    onChange={(v) => updateFormField("vendor_name", v)}
                    evidenceStatus={getFieldEvidenceStatus(
                      "vendor_name",
                      form.vendor_name,
                      dataExtraction.data,
                      evidenceByField,
                      combinedText,
                      review,
                    )}
                    disabled={anyJobRunning}
                  />
                  <ReviewInputField
                    id="vendor_tax_id"
                    label="Tax ID"
                    value={form.vendor_tax_id}
                    onChange={(v) => updateFormField("vendor_tax_id", v)}
                    evidenceStatus={getFieldEvidenceStatus(
                      "vendor_tax_id",
                      form.vendor_tax_id,
                      dataExtraction.data,
                      evidenceByField,
                      combinedText,
                      review,
                    )}
                    mono
                    disabled={anyJobRunning}
                  />
                  <div className="sm:col-span-2">
                    <ReviewInputField
                      id="vendor_address"
                      label="Vendor Address"
                      value={form.vendor_address}
                      onChange={(v) => updateFormField("vendor_address", v)}
                      evidenceStatus={getFieldEvidenceStatus(
                        "vendor_address",
                        form.vendor_address,
                        dataExtraction.data,
                        evidenceByField,
                        combinedText,
                        review,
                      )}
                      disabled={anyJobRunning}
                    />
                  </div>
                  <ReviewInputField
                    id="invoice_number"
                    label="Invoice Number"
                    value={form.invoice_number}
                    onChange={(v) => updateFormField("invoice_number", v)}
                    evidenceStatus={getFieldEvidenceStatus(
                      "invoice_number",
                      form.invoice_number,
                      dataExtraction.data,
                      evidenceByField,
                      combinedText,
                      review,
                    )}
                    mono
                    disabled={anyJobRunning}
                  />
                  <ReviewInputField
                    id="currency"
                    label="Currency"
                    value={form.currency}
                    onChange={(v) => updateFormField("currency", v)}
                    evidenceStatus={getFieldEvidenceStatus(
                      "currency",
                      form.currency,
                      dataExtraction.data,
                      evidenceByField,
                      combinedText,
                      review,
                    )}
                    placeholder="e.g. AUD, USD, INR"
                    mono
                    disabled={anyJobRunning}
                  />
                  <ReviewInputField
                    id="invoice_date"
                    label="Invoice Date"
                    type="date"
                    value={form.invoice_date}
                    onChange={(v) => updateFormField("invoice_date", v)}
                    evidenceStatus={getFieldEvidenceStatus(
                      "invoice_date",
                      form.invoice_date,
                      dataExtraction.data,
                      evidenceByField,
                      combinedText,
                      review,
                    )}
                    mono
                    disabled={anyJobRunning}
                  />
                  <ReviewInputField
                    id="due_date"
                    label="Due Date"
                    type="date"
                    value={form.due_date}
                    onChange={(v) => updateFormField("due_date", v)}
                    evidenceStatus={getFieldEvidenceStatus(
                      "due_date",
                      form.due_date,
                      dataExtraction.data,
                      evidenceByField,
                      combinedText,
                      review,
                    )}
                    mono
                    disabled={anyJobRunning}
                  />
                  <ReviewInputField
                    id="purchase_order_number"
                    label="PO Number"
                    value={form.purchase_order_number}
                    onChange={(v) =>
                      updateFormField("purchase_order_number", v)
                    }
                    evidenceStatus={null}
                    mono
                    disabled={anyJobRunning}
                  />
                </div>

                {/* Line Items */}
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <h3 className="text-sm font-semibold text-slate-900">
                      Line Items ({form.line_items.length})
                    </h3>
                    <button
                      type="button"
                      onClick={addLineItem}
                      disabled={anyJobRunning}
                      className="rounded border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                    >
                      + Add Line Item
                    </button>
                  </div>

                  {form.line_items.length === 0 ? (
                    <p className="rounded border border-dashed border-slate-300 bg-slate-50 px-3 py-3 text-xs text-slate-500">
                      No line items recorded.
                    </p>
                  ) : (
                    <div className="overflow-x-auto rounded border border-slate-200">
                      <table className="w-full border-collapse text-left text-xs">
                        <thead>
                          <tr className="border-b border-slate-200 bg-slate-50 text-slate-600">
                            <th className="px-2 py-2">Description</th>
                            <th className="px-2 py-2">Qty</th>
                            <th className="px-2 py-2">Unit Price</th>
                            <th className="px-2 py-2">Tax %</th>
                            <th className="px-2 py-2">Amount</th>
                            <th className="px-2 py-2"></th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-200">
                          {form.line_items.map((item, idx) => (
                            <tr key={idx}>
                              <td className="p-1.5">
                                <input
                                  type="text"
                                  aria-label={`Line item ${idx + 1} description`}
                                  value={item.description}
                                  onChange={(e) =>
                                    updateLineItem(
                                      idx,
                                      "description",
                                      e.target.value,
                                    )
                                  }
                                  className="w-full min-w-[140px] rounded border border-slate-300 px-2 py-1 text-xs"
                                />
                              </td>
                              <td className="p-1.5">
                                <input
                                  type="text"
                                  aria-label={`Line item ${idx + 1} quantity`}
                                  value={item.quantity}
                                  onChange={(e) =>
                                    updateLineItem(
                                      idx,
                                      "quantity",
                                      e.target.value,
                                    )
                                  }
                                  className="w-16 rounded border border-slate-300 px-2 py-1 text-right font-mono text-xs"
                                />
                              </td>
                              <td className="p-1.5">
                                <input
                                  type="text"
                                  aria-label={`Line item ${idx + 1} unit price`}
                                  value={item.unit_price}
                                  onChange={(e) =>
                                    updateLineItem(
                                      idx,
                                      "unit_price",
                                      e.target.value,
                                    )
                                  }
                                  className="w-20 rounded border border-slate-300 px-2 py-1 text-right font-mono text-xs"
                                />
                              </td>
                              <td className="p-1.5">
                                <input
                                  type="text"
                                  aria-label={`Line item ${idx + 1} tax rate`}
                                  value={item.tax_rate}
                                  onChange={(e) =>
                                    updateLineItem(
                                      idx,
                                      "tax_rate",
                                      e.target.value,
                                    )
                                  }
                                  className="w-16 rounded border border-slate-300 px-2 py-1 text-right font-mono text-xs"
                                />
                              </td>
                              <td className="p-1.5">
                                <input
                                  type="text"
                                  aria-label={`Line item ${idx + 1} amount`}
                                  value={item.amount}
                                  onChange={(e) =>
                                    updateLineItem(
                                      idx,
                                      "amount",
                                      e.target.value,
                                    )
                                  }
                                  className="w-24 rounded border border-slate-300 px-2 py-1 text-right font-mono text-xs"
                                />
                              </td>
                              <td className="p-1.5 text-right">
                                <button
                                  type="button"
                                  onClick={() => removeLineItem(idx)}
                                  className="text-xs text-rose-700 hover:underline"
                                >
                                  Remove
                                </button>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>

                {/* Totals */}
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                  <ReviewInputField
                    id="subtotal"
                    label="Subtotal"
                    value={form.subtotal}
                    onChange={(v) => updateFormField("subtotal", v)}
                    evidenceStatus={getFieldEvidenceStatus(
                      "subtotal",
                      form.subtotal,
                      dataExtraction.data,
                      evidenceByField,
                      combinedText,
                      review,
                    )}
                    mono
                    disabled={anyJobRunning}
                  />
                  <ReviewInputField
                    id="tax_amount"
                    label="Tax Amount"
                    value={form.tax_amount}
                    onChange={(v) => updateFormField("tax_amount", v)}
                    evidenceStatus={getFieldEvidenceStatus(
                      "tax_amount",
                      form.tax_amount,
                      dataExtraction.data,
                      evidenceByField,
                      combinedText,
                      review,
                    )}
                    mono
                    disabled={anyJobRunning}
                  />
                  <ReviewInputField
                    id="grand_total"
                    label="Grand Total"
                    value={form.grand_total}
                    onChange={(v) => updateFormField("grand_total", v)}
                    evidenceStatus={getFieldEvidenceStatus(
                      "grand_total",
                      form.grand_total,
                      dataExtraction.data,
                      evidenceByField,
                      combinedText,
                      review,
                    )}
                    mono
                    disabled={anyJobRunning}
                  />
                  <ReviewInputField
                    id="discount_amount"
                    label="Discount"
                    value={form.discount_amount}
                    onChange={(v) => updateFormField("discount_amount", v)}
                    evidenceStatus={null}
                    mono
                    disabled={anyJobRunning}
                  />
                  <ReviewInputField
                    id="shipping_amount"
                    label="Shipping"
                    value={form.shipping_amount}
                    onChange={(v) => updateFormField("shipping_amount", v)}
                    evidenceStatus={null}
                    mono
                    disabled={anyJobRunning}
                  />
                </div>

                {saveError && (
                  <div
                    role="alert"
                    className="rounded border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800"
                  >
                    {saveError}
                  </div>
                )}

                {saveMessage && (
                  <div
                    role="status"
                    className="rounded border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900"
                  >
                    {saveMessage}
                  </div>
                )}

                <div className="flex flex-wrap items-center gap-3 border-t border-slate-200 pt-4">
                  <button
                    type="submit"
                    disabled={!isDirty || anyJobRunning}
                    className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {isSavingEdits
                      ? "Saving & Re-verifying..."
                      : "Save Changes"}
                  </button>
                  {isDirty && (
                    <button
                      type="button"
                      onClick={() => {
                        setForm(toFormState(dataExtraction.data));
                        setSaveError(null);
                        setSaveMessage(null);
                      }}
                      disabled={anyJobRunning}
                      className="rounded-md border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
                    >
                      Reset Unsaved Edits
                    </button>
                  )}
                  <span className="text-xs text-slate-500">
                    Saving automatically re-runs verification checks.
                  </span>
                </div>
              </form>
            )}
          </section>

          {/* Human Review Decision & Audit History */}
          <section className="space-y-4 rounded-lg border border-slate-200 bg-white p-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-base font-semibold text-slate-900">
                  Review Decision
                </h2>
                <p className="text-xs text-slate-500">
                  Reviewer recorded as Demo User (authentication is not
                  implemented in this prototype).
                </p>
              </div>
              <StatusBadge status={review?.review_status ?? "Pending Review"} />
            </div>

            {review && review.review_status === "Approved" && (
              <div className="rounded border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-900">
                <p className="font-semibold">
                  Approved by {review.reviewed_by} on{" "}
                  {review.approved_at ? formatDateTime(review.approved_at) : "—"}
                </p>
                {review.approval_note && (
                  <p className="mt-1">Note: {review.approval_note}</p>
                )}
              </div>
            )}

            {review && review.review_status === "Rejected" && (
              <div className="rounded border border-rose-200 bg-rose-50 p-3 text-xs text-rose-900">
                <p className="font-semibold">
                  Rejected by {review.reviewed_by} on{" "}
                  {review.rejected_at ? formatDateTime(review.rejected_at) : "—"}
                </p>
                <p className="mt-1">Reason: {review.rejection_reason}</p>
              </div>
            )}

            {decisionError && (
              <div
                role="alert"
                className="rounded border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800"
              >
                {decisionError}
              </div>
            )}

            {decisionMessage && (
              <div
                role="status"
                className="rounded border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900"
              >
                {decisionMessage}
              </div>
            )}

            {approvalBlockers.length > 0 && (
              <div className="rounded border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
                <p className="font-semibold">
                  Approval is blocked until these issues are resolved:
                </p>
                <ul className="mt-1 list-disc space-y-0.5 pl-4">
                  {approvalBlockers.map((blocker, idx) => (
                    <li key={idx}>{blocker}</li>
                  ))}
                </ul>
              </div>
            )}

            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              {/* Approve Box */}
              <div className="space-y-3 rounded border border-slate-200 p-4">
                <h3 className="text-sm font-semibold text-slate-900">
                  Approve Invoice
                </h3>
                <div className="space-y-1">
                  <label
                    htmlFor="approval-note"
                    className="block text-xs font-medium text-slate-700"
                  >
                    Approval Note (optional)
                  </label>
                  <textarea
                    id="approval-note"
                    rows={2}
                    value={approvalNote}
                    onChange={(e) => setApprovalNote(e.target.value)}
                    placeholder="Optional note for audit record..."
                    disabled={!canApprove}
                    className="w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs text-slate-900 disabled:bg-slate-100"
                  />
                </div>
                <button
                  type="button"
                  onClick={() => void handleApproveInvoice()}
                  disabled={!canApprove}
                  className="w-full rounded-md bg-emerald-700 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-800 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {isSubmittingDecision ? "Submitting..." : "Approve Invoice"}
                </button>
              </div>

              {/* Reject Box */}
              <form
                onSubmit={(e) => void handleRejectInvoice(e)}
                className="space-y-3 rounded border border-slate-200 p-4"
              >
                <h3 className="text-sm font-semibold text-slate-900">
                  Reject Invoice
                </h3>
                <div className="space-y-1">
                  <label
                    htmlFor="rejection-reason"
                    className="block text-xs font-medium text-slate-700"
                  >
                    Rejection Reason (required)
                  </label>
                  <textarea
                    id="rejection-reason"
                    rows={2}
                    value={rejectionReason}
                    onChange={(e) => setRejectionReason(e.target.value)}
                    placeholder="Enter reason for rejecting this invoice..."
                    disabled={anyJobRunning}
                    className="w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs text-slate-900"
                  />
                </div>
                <button
                  type="submit"
                  disabled={anyJobRunning || !rejectionReason.trim()}
                  className="w-full rounded-md bg-rose-700 px-4 py-2 text-sm font-medium text-white hover:bg-rose-800 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {isSubmittingDecision ? "Submitting..." : "Reject Invoice"}
                </button>
              </form>
            </div>

            {review && review.history.length > 0 && (
              <div className="space-y-2 border-t border-slate-200 pt-4">
                <h3 className="text-sm font-semibold text-slate-900">
                  Review &amp; Audit History
                </h3>
                <ul className="divide-y divide-slate-200 rounded border border-slate-200 text-xs">
                  {[...review.history].reverse().map((entry, idx) => (
                    <li key={idx} className="space-y-0.5 px-3 py-2">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold text-slate-900">
                          {entry.summary}
                        </span>
                        <span className="text-slate-500">
                          {formatDateTime(entry.timestamp)}
                        </span>
                      </div>
                      <p className="text-slate-600">Actor: {entry.actor}</p>
                      {entry.changed_field && (
                        <p className="font-mono text-[11px] text-slate-700">
                          {entry.changed_field}:{" "}
                          {entry.previous_value ?? "null"} &rarr;{" "}
                          {entry.new_value ?? "null"}
                        </p>
                      )}
                      {entry.reason && (
                        <p className="text-slate-700">Reason: {entry.reason}</p>
                      )}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
