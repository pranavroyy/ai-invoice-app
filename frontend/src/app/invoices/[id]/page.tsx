"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { StatusBadge } from "@/components/StatusBadge";
import {
  extractInvoiceData,
  extractInvoiceText,
  fetchExtractionState,
  fetchInvoiceById,
  NETWORK_ERROR_MESSAGE,
  verifyInvoice,
  type CheckStatus,
  type FieldEvidence,
  type InvoiceDataExtractionResponse,
  type InvoiceRecord,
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

const FIELD_LABELS: Record<string, string> = {
  vendor_name: "Vendor Name",
  vendor_address: "Vendor Address",
  vendor_tax_id: "Vendor Tax ID",
  invoice_number: "Invoice Number",
  invoice_date: "Invoice Date",
  due_date: "Due Date",
  currency: "Currency",
  purchase_order_number: "PO Number",
  subtotal: "Subtotal",
  tax_amount: "Tax Amount",
  discount_amount: "Discount",
  shipping_amount: "Shipping",
  grand_total: "Grand Total",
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
    };
  }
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

function ExtractedField({
  label,
  value,
  evidence,
  mono = false,
}: {
  label: string;
  value: string | null;
  evidence?: string;
  mono?: boolean;
}) {
  return (
    <div className="rounded-md border border-slate-200 bg-slate-50/70 p-3">
      <dt className="text-xs font-medium uppercase tracking-wide text-slate-500">
        {label}
      </dt>
      <dd
        className={`mt-1 text-sm ${
          value
            ? `${mono ? "font-mono" : "font-medium"} text-slate-900`
            : "italic text-slate-400"
        }`}
      >
        {value ?? "Missing / not found"}
      </dd>
      {evidence && (
        <p className="mt-1.5 border-l-2 border-blue-300 pl-2 text-xs text-slate-600">
          &ldquo;{evidence}&rdquo;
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

  useEffect(() => {
    if (!invoiceId) return;
    const controller = new AbortController();
    void loadInvoicePageData(invoiceId, controller.signal).then((result) => {
      if (!result) return;
      setDetailState({ ...result.detail, loading: false });
      setExtraction(result.textExtraction);
      setDataExtraction(result.dataExtraction);
      setVerification(result.verification);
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

    try {
      const result = await extractInvoiceData(invoiceId);
      setDataExtraction(result);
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
    } catch (error) {
      setVerificationError(
        error instanceof Error ? error.message : NETWORK_ERROR_MESSAGE,
      );
    } finally {
      setIsVerifying(false);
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
  const hasUsableText = Boolean(extraction && extraction.combined_text.trim());
  const hasExtractedData = Boolean(dataExtraction);
  const anyJobRunning = isExtracting || isExtractingData || isVerifying;

  const extractTextButtonLabel = isExtracting
    ? "Extracting Text..."
    : extractionError || extraction
      ? "Retry Extraction"
      : "Extract Text";
  const extractDataButtonLabel = isExtractingData
    ? "Extracting Invoice Data..."
    : dataExtractionError || dataExtraction
      ? "Retry Extraction"
      : "Extract Invoice Data";
  const verifyButtonLabel = isVerifying
    ? "Verifying..."
    : verificationError || verification
      ? "Re-verify Invoice"
      : "Verify Invoice";

  const evidenceByField = dataExtraction
    ? buildEvidenceLookup(dataExtraction.evidence)
    : {};

  const verificationStale = Boolean(
    verification &&
      dataExtraction &&
      new Date(dataExtraction.extracted_at).getTime() >
        new Date(verification.verified_at).getTime(),
  );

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

  return (
    <div className="space-y-6">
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
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => void handleExtractText()}
            disabled={anyJobRunning}
            className="rounded-md border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {extractTextButtonLabel}
          </button>
          <button
            type="button"
            onClick={() => void handleExtractData()}
            disabled={!hasUsableText || anyJobRunning}
            className="rounded-md border border-blue-700 bg-white px-3.5 py-2 text-sm font-medium text-blue-700 hover:bg-blue-50 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {extractDataButtonLabel}
          </button>
          <button
            type="button"
            onClick={() => void handleVerifyInvoice()}
            disabled={!hasExtractedData || anyJobRunning}
            className="rounded-md bg-blue-700 px-4 py-2 text-sm font-medium text-white hover:bg-blue-800 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {verifyButtonLabel}
          </button>
        </div>
      </div>

      <dl className="grid grid-cols-1 gap-4 rounded-lg border border-slate-200 bg-white p-5 text-sm sm:grid-cols-4">
        <div>
          <dt className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Invoice ID
          </dt>
          <dd className="mt-1 break-all font-mono text-xs text-slate-800">
            {invoice.id}
          </dd>
        </div>
        <div>
          <dt className="text-xs font-medium uppercase tracking-wide text-slate-500">
            File Type
          </dt>
          <dd className="mt-1 font-medium text-slate-900">
            {invoice.file_type} ({formatFileSize(invoice.file_size)})
          </dd>
        </div>
        <div>
          <dt className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Content Type
          </dt>
          <dd className="mt-1 font-mono text-xs text-slate-700">
            {invoice.content_type}
          </dd>
        </div>
        <div>
          <dt className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Uploaded At
          </dt>
          <dd className="mt-1 text-slate-700">
            {formatDateTime(invoice.uploaded_at)}
          </dd>
        </div>
      </dl>

      {/* Phase 4: Verification Results */}
      <section className="space-y-4 rounded-lg border border-slate-200 border-t-2 border-t-emerald-600 bg-white p-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold text-slate-900">
              Invoice Verification
            </h2>
            <p className="text-xs text-slate-500">
              Deterministic checks for required fields, arithmetic consistency, dates, and duplicate invoices.
            </p>
          </div>

          {verification && (
            <StatusBadge status={verification.verification_status} />
          )}
        </div>

        {verificationStale && (
          <div
            role="status"
            className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-amber-200 bg-amber-50 px-4 py-2.5 text-xs text-amber-900"
          >
            <span>
              Extracted invoice data was updated after the last verification run. Re-verify to check the latest data.
            </span>
            <button
              type="button"
              onClick={() => void handleVerifyInvoice()}
              disabled={anyJobRunning}
              className="rounded border border-amber-300 bg-white px-2.5 py-1 font-medium text-amber-900 hover:bg-amber-100 disabled:opacity-50"
            >
              Re-verify Now
            </button>
          </div>
        )}

        {isVerifying && (
          <div
            role="status"
            aria-live="polite"
            className="rounded-md border border-blue-200 bg-blue-50 px-4 py-3 text-sm text-blue-900"
          >
            Running deterministic verification checks...
          </div>
        )}

        {verificationError && (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
          >
            <span>{verificationError}</span>
            <button
              type="button"
              onClick={() => void handleVerifyInvoice()}
              disabled={!hasExtractedData || anyJobRunning}
              className="rounded border border-rose-300 bg-white px-3 py-1 text-xs font-medium text-rose-800 hover:bg-rose-100 disabled:opacity-50"
            >
              Retry Verification
            </button>
          </div>
        )}

        {!isVerifying && !verification && !verificationError && (
          <div className="rounded-md border border-dashed border-slate-300 bg-slate-50 px-4 py-6 text-center text-sm text-slate-600">
            {!hasExtractedData ? (
              <span>
                Run{" "}
                <span className="font-medium text-slate-900">
                  Extract Invoice Data
                </span>{" "}
                first, then click{" "}
                <span className="font-medium text-slate-900">
                  Verify Invoice
                </span>
                .
              </span>
            ) : (
              <span>
                Structured data is ready. Click{" "}
                <span className="font-medium text-slate-900">
                  Verify Invoice
                </span>{" "}
                to run automated verification checks.
              </span>
            )}
          </div>
        )}

        {verification && (
          <div className="space-y-4">
            <dl className="grid grid-cols-2 gap-3 rounded-md border border-slate-200 bg-slate-50 p-4 text-xs sm:grid-cols-5">
              <div>
                <dt className="font-medium uppercase tracking-wide text-slate-500">
                  Status
                </dt>
                <dd className="mt-1 font-semibold text-slate-900">
                  {verification.verification_status}
                </dd>
              </div>
              <div>
                <dt className="font-medium uppercase tracking-wide text-slate-500">
                  Passed
                </dt>
                <dd className="mt-1 font-semibold text-emerald-700">
                  {verification.checks_passed.length}
                </dd>
              </div>
              <div>
                <dt className="font-medium uppercase tracking-wide text-slate-500">
                  Failed
                </dt>
                <dd className="mt-1 font-semibold text-rose-700">
                  {verification.checks_failed.length}
                </dd>
              </div>
              <div>
                <dt className="font-medium uppercase tracking-wide text-slate-500">
                  Warnings
                </dt>
                <dd className="mt-1 font-semibold text-amber-700">
                  {verification.warnings.length}
                </dd>
              </div>
              <div>
                <dt className="font-medium uppercase tracking-wide text-slate-500">
                  Verified At
                </dt>
                <dd className="mt-1 text-slate-700">
                  {formatDateTime(verification.verified_at)}
                </dd>
              </div>
            </dl>

            {verification.verification_status === "Verified" && (
              <p className="rounded-md border border-emerald-200 bg-emerald-50 px-3.5 py-2 text-xs text-emerald-900">
                Automated checks passed. This does not confirm that the invoice is genuine, authorized, or approved for payment.
              </p>
            )}

            {verification.duplicate_matches.length > 0 && (
              <div
                role="alert"
                className="space-y-2 rounded-md border border-rose-200 bg-rose-50 p-4 text-sm text-rose-900"
              >
                <p className="font-semibold">
                  Possible Duplicate Invoices ({verification.duplicate_matches.length})
                </p>
                <div className="overflow-x-auto rounded border border-rose-200 bg-white">
                  <table className="w-full border-collapse text-left text-xs text-slate-800">
                    <thead>
                      <tr className="border-b border-rose-200 bg-rose-50/60 font-semibold text-rose-900">
                        <th scope="col" className="px-3 py-2">
                          Invoice
                        </th>
                        <th scope="col" className="px-3 py-2">
                          Vendor
                        </th>
                        <th scope="col" className="px-3 py-2">
                          Invoice #
                        </th>
                        <th scope="col" className="px-3 py-2">
                          Invoice Date
                        </th>
                        <th scope="col" className="px-3 py-2 text-right">
                          Amount
                        </th>
                        <th scope="col" className="px-3 py-2">
                          Reason
                        </th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-rose-100">
                      {verification.duplicate_matches.map((match) => (
                        <tr key={match.invoice_id}>
                          <td className="px-3 py-2">
                            <Link
                              href={`/invoices/${match.invoice_id}`}
                              className="font-medium text-blue-700 hover:underline"
                            >
                              {match.original_filename ?? match.invoice_id}
                            </Link>
                          </td>
                          <td className="px-3 py-2">
                            {match.vendor_name ?? "—"}
                          </td>
                          <td className="px-3 py-2 font-mono">
                            {match.invoice_number ?? "—"}
                          </td>
                          <td className="px-3 py-2 font-mono">
                            {match.invoice_date ?? "—"}
                          </td>
                          <td className="px-3 py-2 text-right font-mono">
                            {formatMoneyValue(match.grand_total, match.currency) ??
                              "—"}
                          </td>
                          <td className="px-3 py-2 text-slate-600">
                            {match.match_reason}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            <div className="space-y-2.5">
              <h3 className="text-sm font-semibold text-slate-900">
                Verification Checks
              </h3>
              <ul className="space-y-2">
                {orderedChecks.map((check) => {
                  const detailEntries = Object.entries(check.details).filter(
                    ([, val]) => val !== null && val !== "",
                  );

                  return (
                    <li
                      key={check.check_name}
                      className="rounded-md border border-slate-200 p-3.5 text-sm"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-medium text-slate-900">
                          {CHECK_LABELS[check.check_name] ?? check.check_name}
                        </span>
                        <span
                          className={`inline-block rounded border px-2 py-0.5 text-xs font-medium uppercase ${CHECK_BADGE_STYLES[check.status]}`}
                        >
                          {check.status}
                        </span>
                      </div>

                      <p className="mt-1.5 text-xs text-slate-700">
                        {check.message}
                      </p>

                      {detailEntries.length > 0 && (
                        <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 rounded bg-slate-50 px-2.5 py-1.5 font-mono text-[11px] text-slate-600">
                          {detailEntries.map(([key, val]) => (
                            <span key={key}>
                              <span className="text-slate-500">{key}:</span>{" "}
                              {val}
                            </span>
                          ))}
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            </div>
          </div>
        )}
      </section>

      {/* Phase 3: Structured Invoice Data */}
      <section className="space-y-4 rounded-lg border border-slate-200 border-t-2 border-t-blue-700 bg-white p-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold text-slate-900">
              Structured Invoice Data
            </h2>
            <p className="text-xs text-slate-500">
              Extracts vendor details, invoice metadata, totals, and line items using Gemini from extracted text.
            </p>
          </div>
        </div>

        {isExtractingData && (
          <div
            role="status"
            aria-live="polite"
            className="rounded-md border border-blue-200 bg-blue-50 px-4 py-3 text-sm text-blue-900"
          >
            Extracting structured invoice fields with Gemini... Please wait.
          </div>
        )}

        {dataExtractionError && (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
          >
            <span>{dataExtractionError}</span>
            <button
              type="button"
              onClick={() => void handleExtractData()}
              disabled={!hasUsableText || anyJobRunning}
              className="rounded border border-rose-300 bg-white px-3 py-1 text-xs font-medium text-rose-800 hover:bg-rose-100 disabled:opacity-50"
            >
              Retry Extraction
            </button>
          </div>
        )}

        {!isExtractingData && !dataExtraction && !dataExtractionError && (
          <div className="rounded-md border border-dashed border-slate-300 bg-slate-50 px-4 py-6 text-center text-sm text-slate-600">
            {!extraction ? (
              <span>
                Run <span className="font-medium text-slate-900">Extract Text</span>{" "}
                first, then click{" "}
                <span className="font-medium text-slate-900">
                  Extract Invoice Data
                </span>
                .
              </span>
            ) : !hasUsableText ? (
              <span>
                No readable text was extracted from this file, so structured
                invoice data cannot be extracted.
              </span>
            ) : (
              <span>
                Text extraction is ready. Click{" "}
                <span className="font-medium text-slate-900">
                  Extract Invoice Data
                </span>{" "}
                to parse structured fields.
              </span>
            )}
          </div>
        )}

        {dataExtraction && (
          <div className="space-y-5">
            <dl className="grid grid-cols-1 gap-3 rounded-md border border-slate-200 bg-slate-50 p-4 text-xs sm:grid-cols-3">
              <div>
                <dt className="font-medium uppercase tracking-wide text-slate-500">
                  Extraction Status
                </dt>
                <dd className="mt-1 font-mono text-slate-900">
                  {dataExtraction.extraction_status}
                </dd>
              </div>
              <div>
                <dt className="font-medium uppercase tracking-wide text-slate-500">
                  Model
                </dt>
                <dd className="mt-1 font-mono text-slate-900">
                  {dataExtraction.model_name}
                </dd>
              </div>
              <div>
                <dt className="font-medium uppercase tracking-wide text-slate-500">
                  Extracted At
                </dt>
                <dd className="mt-1 text-slate-700">
                  {formatDateTime(dataExtraction.extracted_at)}
                </dd>
              </div>
            </dl>

            {dataExtraction.warnings.length > 0 && (
              <div
                role="alert"
                className="rounded-md border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900"
              >
                <p className="font-semibold">Extraction Warnings</p>
                <ul className="mt-1 list-disc space-y-0.5 pl-5 text-xs">
                  {dataExtraction.warnings.map((warning, idx) => (
                    <li key={idx}>{warning}</li>
                  ))}
                </ul>
              </div>
            )}

            <div className="space-y-2">
              <h3 className="text-sm font-semibold text-slate-900">
                Vendor &amp; Invoice Details
              </h3>
              <dl className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <ExtractedField
                  label="Vendor Name"
                  value={dataExtraction.data.vendor_name}
                  evidence={evidenceByField.vendor_name}
                />
                <ExtractedField
                  label="Vendor Tax ID"
                  value={dataExtraction.data.vendor_tax_id}
                  evidence={evidenceByField.vendor_tax_id}
                  mono
                />
                <ExtractedField
                  label="Vendor Address"
                  value={dataExtraction.data.vendor_address}
                  evidence={evidenceByField.vendor_address}
                />
                <ExtractedField
                  label="Invoice Number"
                  value={dataExtraction.data.invoice_number}
                  evidence={evidenceByField.invoice_number}
                  mono
                />
                <ExtractedField
                  label="Invoice Date"
                  value={dataExtraction.data.invoice_date}
                  evidence={evidenceByField.invoice_date}
                  mono
                />
                <ExtractedField
                  label="Due Date"
                  value={dataExtraction.data.due_date}
                  evidence={evidenceByField.due_date}
                  mono
                />
                <ExtractedField
                  label="Currency"
                  value={dataExtraction.data.currency}
                  evidence={evidenceByField.currency}
                  mono
                />
                <ExtractedField
                  label="Purchase Order #"
                  value={dataExtraction.data.purchase_order_number}
                  evidence={evidenceByField.purchase_order_number}
                  mono
                />
              </dl>
            </div>

            <div className="space-y-2">
              <h3 className="text-sm font-semibold text-slate-900">Totals</h3>
              <dl className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
                <ExtractedField
                  label="Subtotal"
                  value={formatMoneyValue(
                    dataExtraction.data.subtotal,
                    dataExtraction.data.currency,
                  )}
                  evidence={evidenceByField.subtotal}
                  mono
                />
                <ExtractedField
                  label="Tax Amount"
                  value={formatMoneyValue(
                    dataExtraction.data.tax_amount,
                    dataExtraction.data.currency,
                  )}
                  evidence={evidenceByField.tax_amount}
                  mono
                />
                <ExtractedField
                  label="Discount"
                  value={formatMoneyValue(
                    dataExtraction.data.discount_amount,
                    dataExtraction.data.currency,
                  )}
                  evidence={evidenceByField.discount_amount}
                  mono
                />
                <ExtractedField
                  label="Shipping"
                  value={formatMoneyValue(
                    dataExtraction.data.shipping_amount,
                    dataExtraction.data.currency,
                  )}
                  evidence={evidenceByField.shipping_amount}
                  mono
                />
                <ExtractedField
                  label="Grand Total"
                  value={formatMoneyValue(
                    dataExtraction.data.grand_total,
                    dataExtraction.data.currency,
                  )}
                  evidence={evidenceByField.grand_total}
                  mono
                />
              </dl>
            </div>

            <div className="space-y-2">
              <h3 className="text-sm font-semibold text-slate-900">
                Line Items ({dataExtraction.data.line_items.length})
              </h3>
              {dataExtraction.data.line_items.length === 0 ? (
                <p className="rounded-md border border-dashed border-slate-300 bg-slate-50 px-4 py-4 text-xs text-slate-500">
                  No line items were extracted from the invoice text.
                </p>
              ) : (
                <div className="overflow-x-auto rounded-md border border-slate-200">
                  <table className="w-full border-collapse text-left text-xs">
                    <thead>
                      <tr className="border-b border-slate-200 bg-slate-50 font-semibold uppercase tracking-wide text-slate-600">
                        <th scope="col" className="px-3 py-2.5">
                          Description
                        </th>
                        <th scope="col" className="px-3 py-2.5 text-right">
                          Quantity
                        </th>
                        <th scope="col" className="px-3 py-2.5 text-right">
                          Unit Price
                        </th>
                        <th scope="col" className="px-3 py-2.5 text-right">
                          Tax Rate
                        </th>
                        <th scope="col" className="px-3 py-2.5 text-right">
                          Amount
                        </th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-200">
                      {dataExtraction.data.line_items.map((item, idx) => (
                        <tr key={idx}>
                          <td className="px-3 py-2.5 text-slate-900">
                            {item.description ?? (
                              <span className="italic text-slate-400">
                                Missing
                              </span>
                            )}
                          </td>
                          <td className="whitespace-nowrap px-3 py-2.5 text-right font-mono text-slate-700">
                            {item.quantity ?? "—"}
                          </td>
                          <td className="whitespace-nowrap px-3 py-2.5 text-right font-mono text-slate-700">
                            {item.unit_price ?? "—"}
                          </td>
                          <td className="whitespace-nowrap px-3 py-2.5 text-right font-mono text-slate-700">
                            {item.tax_rate ?? "—"}
                          </td>
                          <td className="whitespace-nowrap px-3 py-2.5 text-right font-mono font-medium text-slate-900">
                            {item.amount ?? "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>

            {dataExtraction.evidence.length > 0 && (
              <div className="space-y-2">
                <h3 className="text-sm font-semibold text-slate-900">
                  Evidence Snippets
                </h3>
                <ul className="divide-y divide-slate-200 rounded-md border border-slate-200 bg-slate-50/50 text-xs">
                  {dataExtraction.evidence.map((item, idx) => (
                    <li
                      key={`${item.field_name}-${idx}`}
                      className="flex flex-wrap items-baseline gap-2 px-3 py-2"
                    >
                      <span className="font-semibold text-slate-700">
                        {FIELD_LABELS[item.field_name] ?? item.field_name}:
                      </span>
                      <span className="font-mono text-slate-600">
                        &ldquo;{item.snippet}&rdquo;
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}
      </section>

      {/* Phase 2: Extracted Text */}
      <section className="space-y-4 rounded-lg border border-slate-200 bg-white p-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold text-slate-900">
              Extracted Text
            </h2>
            <p className="text-xs text-slate-500">
              Extracts selectable PDF text or runs Tesseract OCR on scanned pages and images.
            </p>
          </div>

          {extraction && (
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => void handleCopyText()}
                disabled={!extraction.combined_text}
                className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {copyStatus === "copied"
                  ? "Copied!"
                  : copyStatus === "failed"
                    ? "Copy Failed"
                    : "Copy Text"}
              </button>
            </div>
          )}
        </div>

        {isExtracting && (
          <div
            role="status"
            aria-live="polite"
            className="rounded-md border border-blue-200 bg-blue-50 px-4 py-3 text-sm text-blue-900"
          >
            Extracting text from invoice... Please wait while pages are processed.
          </div>
        )}

        {extractionError && (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
          >
            <span>{extractionError}</span>
            <button
              type="button"
              onClick={() => void handleExtractText()}
              disabled={anyJobRunning}
              className="rounded border border-rose-300 bg-white px-3 py-1 text-xs font-medium text-rose-800 hover:bg-rose-100 disabled:opacity-50"
            >
              Retry Extraction
            </button>
          </div>
        )}

        {!isExtracting && !extraction && !extractionError && (
          <div className="rounded-md border border-dashed border-slate-300 bg-slate-50 px-4 py-8 text-center text-sm text-slate-600">
            Click <span className="font-medium text-slate-900">Extract Text</span>{" "}
            above to extract text from this invoice.
          </div>
        )}

        {extraction && (
          <div className="space-y-4">
            <dl className="grid grid-cols-1 gap-3 rounded-md border border-slate-200 bg-slate-50 p-4 text-xs sm:grid-cols-4">
              <div>
                <dt className="font-medium uppercase tracking-wide text-slate-500">
                  Extraction Method
                </dt>
                <dd className="mt-1 font-medium text-slate-900">
                  {METHOD_LABELS[extraction.extraction_method] ??
                    extraction.extraction_method}
                </dd>
              </div>
              <div>
                <dt className="font-medium uppercase tracking-wide text-slate-500">
                  Page Count
                </dt>
                <dd className="mt-1 font-semibold text-slate-900">
                  {extraction.page_count}
                </dd>
              </div>
              <div>
                <dt className="font-medium uppercase tracking-wide text-slate-500">
                  Status
                </dt>
                <dd className="mt-1 font-mono text-slate-800">
                  {extraction.extraction_status}
                </dd>
              </div>
              <div>
                <dt className="font-medium uppercase tracking-wide text-slate-500">
                  Extracted At
                </dt>
                <dd className="mt-1 text-slate-700">
                  {formatDateTime(extraction.extracted_at)}
                </dd>
              </div>
            </dl>

            {extraction.warnings.length > 0 && (
              <div
                role="alert"
                className="rounded-md border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900"
              >
                <p className="font-semibold">Warnings</p>
                <ul className="mt-1 list-disc space-y-0.5 pl-5 text-xs">
                  {extraction.warnings.map((warning, idx) => (
                    <li key={idx}>{warning}</li>
                  ))}
                </ul>
              </div>
            )}

            <div className="space-y-3">
              {extraction.pages.map((page) => (
                <div
                  key={page.page_number}
                  className="rounded-md border border-slate-200"
                >
                  <div className="border-b border-slate-200 bg-slate-50 px-4 py-2 text-xs font-semibold text-slate-700">
                    Page {page.page_number}
                  </div>
                  <div className="p-4">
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
          </div>
        )}
      </section>
    </div>
  );
}
