export const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8001"
).replace(/\/+$/, "");

export const NETWORK_ERROR_MESSAGE =
  "Unable to connect to the server. Please check your connection and try again.";

export type ApiErrorKind = "network" | "http";

export class ApiError extends Error {
  readonly kind: ApiErrorKind;
  readonly status?: number;

  constructor(message: string, kind: ApiErrorKind, status?: number) {
    super(message);
    this.name = "ApiError";
    this.kind = kind;
    this.status = status;
  }
}

export interface HealthResponse {
  status: string;
  service: string;
  environment: string;
}

export interface InvoiceRecord {
  id: string;
  original_filename: string;
  file_type: string;
  content_type: string;
  file_size: number;
  uploaded_at: string;
  status: string;
}

export interface ExtractedPage {
  page_number: number;
  extracted_text: string;
}

export interface InvoiceTextExtractionResponse {
  invoice_id: string;
  extraction_status: string;
  extraction_method: string;
  page_count: number;
  pages: ExtractedPage[];
  combined_text: string;
  warnings: string[];
  extracted_at: string;
}

export interface InvoiceLineItem {
  description: string | null;
  quantity: string | number | null;
  unit_price: string | number | null;
  tax_rate: string | number | null;
  amount: string | number | null;
}

export interface InvoiceExtractedData {
  vendor_name: string | null;
  vendor_address: string | null;
  vendor_tax_id: string | null;
  invoice_number: string | null;
  invoice_date: string | null;
  due_date: string | null;
  currency: string | null;
  purchase_order_number: string | null;
  subtotal: string | number | null;
  tax_amount: string | number | null;
  discount_amount: string | number | null;
  shipping_amount: string | number | null;
  grand_total: string | number | null;
  line_items: InvoiceLineItem[];
}

export interface FieldEvidence {
  field_name: string;
  snippet: string;
}

export interface InvoiceDataExtractionResponse {
  invoice_id: string;
  extraction_status: string;
  model_name: string;
  extracted_at: string;
  data: InvoiceExtractedData;
  evidence: FieldEvidence[];
  warnings: string[];
  raw_response: string | null;
}

export type VerificationStatus =
  | "Verified"
  | "Needs Review"
  | "Potential Duplicate";

export type CheckStatus = "passed" | "failed" | "warning" | "skipped";

export interface VerificationCheckResult {
  check_name: string;
  status: CheckStatus;
  message: string;
  details: Record<string, string | null>;
}

export interface DuplicateMatch {
  invoice_id: string;
  original_filename: string | null;
  vendor_name: string | null;
  invoice_number: string | null;
  invoice_date: string | null;
  grand_total: string | number | null;
  currency: string | null;
  amount_matches: boolean;
  date_matches: boolean;
  match_reason: string;
}

export interface InvoiceVerificationResponse {
  invoice_id: string;
  verification_status: VerificationStatus;
  checks_passed: VerificationCheckResult[];
  checks_failed: VerificationCheckResult[];
  warnings: VerificationCheckResult[];
  checks_skipped: VerificationCheckResult[];
  all_checks: VerificationCheckResult[];
  duplicate_matches: DuplicateMatch[];
  verified_at: string;
}

export interface InvoiceExtractionStateResponse {
  text_extraction: InvoiceTextExtractionResponse | null;
  data_extraction: InvoiceDataExtractionResponse | null;
  verification: InvoiceVerificationResponse | null;
}

function isSafeBackendDetail(detail: string, status: number): boolean {
  if (!detail || detail.length > 300) {
    return false;
  }
  if (status === 500) {
    return false;
  }
  const trimmed = detail.trim();
  if (trimmed.startsWith("<") || trimmed.includes("Traceback")) {
    return false;
  }
  return true;
}

function parseHttpErrorMessage(
  status: number,
  rawBody: string,
  fallback: string,
): string {
  try {
    const parsed = JSON.parse(rawBody) as {
      detail?: string | Array<{ msg?: string }>;
    };

    if (typeof parsed.detail === "string") {
      const trimmed = parsed.detail.trim();
      if (isSafeBackendDetail(trimmed, status)) {
        return trimmed;
      }
    } else if (Array.isArray(parsed.detail) && parsed.detail.length > 0) {
      const firstMsg = parsed.detail[0]?.msg?.trim();
      if (firstMsg && isSafeBackendDetail(firstMsg, status)) {
        return firstMsg;
      }
    }
  } catch {
    // Non-JSON responses (e.g. HTML error pages) fall through to safe fallback.
  }

  if (status >= 500) {
    return "The server encountered an error while processing your request. Please try again.";
  }

  return `${fallback} (HTTP ${status}).`;
}

function isAbortError(error: unknown): boolean {
  return error instanceof Error && error.name === "AbortError";
}

async function requestJson<T>(
  path: string,
  fallbackError: string,
  signal?: AbortSignal,
  method: "GET" | "POST" = "GET",
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      method,
      headers: {
        Accept: "application/json",
      },
      cache: "no-store",
      signal,
    });
  } catch (error) {
    if (isAbortError(error)) {
      throw error;
    }
    throw new ApiError(NETWORK_ERROR_MESSAGE, "network");
  }

  if (!response.ok) {
    const rawBody = await response.text().catch(() => "");
    throw new ApiError(
      parseHttpErrorMessage(response.status, rawBody, fallbackError),
      "http",
      response.status,
    );
  }

  try {
    return (await response.json()) as T;
  } catch {
    throw new ApiError(
      "Received an invalid response from the server.",
      "http",
      response.status,
    );
  }
}

export function fetchHealth(signal?: AbortSignal): Promise<HealthResponse> {
  return requestJson<HealthResponse>(
    "/health",
    "Health check failed",
    signal,
  );
}

export function fetchInvoices(signal?: AbortSignal): Promise<InvoiceRecord[]> {
  return requestJson<InvoiceRecord[]>(
    "/api/invoices",
    "Failed to load invoices",
    signal,
  );
}

export function fetchInvoiceById(
  invoiceId: string,
  signal?: AbortSignal,
): Promise<InvoiceRecord> {
  return requestJson<InvoiceRecord>(
    `/api/invoices/${encodeURIComponent(invoiceId)}`,
    "Failed to load invoice",
    signal,
  );
}

export function extractInvoiceText(
  invoiceId: string,
  signal?: AbortSignal,
): Promise<InvoiceTextExtractionResponse> {
  return requestJson<InvoiceTextExtractionResponse>(
    `/api/invoices/${encodeURIComponent(invoiceId)}/extract-text`,
    "Failed to extract text from invoice",
    signal,
    "POST",
  );
}

export function fetchExtractionState(
  invoiceId: string,
  signal?: AbortSignal,
): Promise<InvoiceExtractionStateResponse> {
  return requestJson<InvoiceExtractionStateResponse>(
    `/api/invoices/${encodeURIComponent(invoiceId)}/extraction-state`,
    "Failed to load saved extraction state",
    signal,
    "GET",
  );
}

export function extractInvoiceData(
  invoiceId: string,
  signal?: AbortSignal,
): Promise<InvoiceDataExtractionResponse> {
  return requestJson<InvoiceDataExtractionResponse>(
    `/api/invoices/${encodeURIComponent(invoiceId)}/extract-data`,
    "Failed to extract structured invoice data",
    signal,
    "POST",
  );
}

export function verifyInvoice(
  invoiceId: string,
  signal?: AbortSignal,
): Promise<InvoiceVerificationResponse> {
  return requestJson<InvoiceVerificationResponse>(
    `/api/invoices/${encodeURIComponent(invoiceId)}/verify`,
    "Failed to verify invoice",
    signal,
    "POST",
  );
}

export function uploadInvoice(
  file: File,
  onProgress?: (percent: number) => void,
): Promise<InvoiceRecord> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();

    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) {
        const percent = Math.round((event.loaded / event.total) * 100);
        onProgress(percent);
      }
    };

    xhr.onload = () => {
      if (xhr.status === 0) {
        reject(new ApiError(NETWORK_ERROR_MESSAGE, "network"));
        return;
      }

      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText) as InvoiceRecord);
        } catch {
          reject(
            new ApiError(
              "Received an invalid response from the server.",
              "http",
              xhr.status,
            ),
          );
        }
        return;
      }

      reject(
        new ApiError(
          parseHttpErrorMessage(
            xhr.status,
            xhr.responseText,
            "Invoice upload failed",
          ),
          "http",
          xhr.status,
        ),
      );
    };

    xhr.onerror = () => {
      reject(new ApiError(NETWORK_ERROR_MESSAGE, "network"));
    };

    xhr.ontimeout = () => {
      reject(new ApiError(NETWORK_ERROR_MESSAGE, "network"));
    };

    try {
      xhr.open("POST", `${API_BASE_URL}/api/invoices/upload`);
      xhr.setRequestHeader("Accept", "application/json");
      const formData = new FormData();
      formData.append("file", file);
      xhr.send(formData);
    } catch {
      reject(new ApiError(NETWORK_ERROR_MESSAGE, "network"));
    }
  });
}
