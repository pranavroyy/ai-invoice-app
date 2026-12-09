"use client";

import Link from "next/link";
import { useRef, useState, type ChangeEvent, type DragEvent } from "react";
import {
  NETWORK_ERROR_MESSAGE,
  uploadInvoice,
  type InvoiceRecord,
} from "@/lib/api";
import { formatFileSize } from "@/lib/format";

const MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024;
const ALLOWED_EXTENSIONS = new Set([".pdf", ".jpg", ".jpeg", ".png"]);
const ALLOWED_MIME_TYPES = new Set([
  "application/pdf",
  "image/jpeg",
  "image/png",
]);

function validateFile(file: File): string | null {
  const dotIndex = file.name.lastIndexOf(".");
  const extension = dotIndex >= 0 ? file.name.slice(dotIndex).toLowerCase() : "";

  if (!ALLOWED_EXTENSIONS.has(extension)) {
    return "Unsupported file format. Allowed: PDF, JPG, JPEG, PNG.";
  }

  if (file.type && !ALLOWED_MIME_TYPES.has(file.type.toLowerCase())) {
    return "Unsupported file MIME type. Allowed: PDF, JPG, JPEG, PNG.";
  }

  if (file.size === 0) {
    return "The selected file is empty.";
  }

  if (file.size > MAX_FILE_SIZE_BYTES) {
    return "File exceeds the 10 MB size limit.";
  }

  return null;
}

export default function UploadInvoicePage() {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [uploadedInvoice, setUploadedInvoice] = useState<InvoiceRecord | null>(
    null,
  );

  const handleFileSelection = (file: File | undefined) => {
    setUploadedInvoice(null);
    if (!file) return;

    const validationError = validateFile(file);
    if (validationError) {
      setSelectedFile(null);
      setErrorMessage(validationError);
      return;
    }

    setErrorMessage(null);
    setSelectedFile(file);
  };

  const handleInputChange = (event: ChangeEvent<HTMLInputElement>) => {
    handleFileSelection(event.target.files?.[0]);
    event.target.value = "";
  };

  const handleDragOver = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    if (!isUploading) setIsDragging(true);
  };

  const handleDragLeave = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setIsDragging(false);
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setIsDragging(false);
    if (isUploading) return;
    handleFileSelection(event.dataTransfer.files?.[0]);
  };

  const handleRemoveFile = () => {
    setSelectedFile(null);
    setErrorMessage(null);
    setUploadProgress(0);
    if (fileInputRef.current) {
      fileInputRef.current.value = "";
    }
  };

  const handleUpload = async () => {
    if (!selectedFile || isUploading) return;

    setIsUploading(true);
    setUploadProgress(0);
    setErrorMessage(null);
    setUploadedInvoice(null);

    try {
      const result = await uploadInvoice(selectedFile, (percent) => {
        setUploadProgress(percent);
      });
      setUploadedInvoice(result);
      setSelectedFile(null);
      setUploadProgress(0);
    } catch (error) {
      setUploadProgress(0);
      setErrorMessage(
        error instanceof Error ? error.message : NETWORK_ERROR_MESSAGE,
      );
    } finally {
      setIsUploading(false);
    }
  };

  return (
    <div className="mx-auto max-w-xl space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">
            Upload Invoice
          </h1>
          <p className="mt-1 text-sm text-slate-600">
            Select a PDF, JPG, JPEG, or PNG invoice up to 10 MB.
          </p>
        </div>

        <Link
          href="/invoices"
          className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
        >
          Invoice History
        </Link>
      </div>

      <div className="space-y-4 rounded-lg border border-slate-200 bg-white p-6">
        <div
          onDragOver={handleDragOver}
          onDragLeave={handleDragLeave}
          onDrop={handleDrop}
          className={`rounded-lg border-2 border-dashed px-6 py-10 text-center ${
            isDragging
              ? "border-blue-600 bg-blue-50/70"
              : "border-slate-300 bg-slate-50/70"
          }`}
        >
          <p className="text-sm font-medium text-slate-800">
            Drag and drop an invoice file here
          </p>
          <p className="mt-1 text-xs text-slate-500">
            PDF, JPG, JPEG, or PNG &middot; Max 10 MB
          </p>

          <input
            ref={fileInputRef}
            type="file"
            accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png"
            onChange={handleInputChange}
            disabled={isUploading}
            className="sr-only"
            aria-label="Select invoice file"
          />

          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            disabled={isUploading}
            className="mt-4 rounded-md border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 hover:bg-slate-100 disabled:opacity-50"
          >
            Browse Files
          </button>
        </div>

        {selectedFile && (
          <div className="flex items-center justify-between gap-4 rounded-md border border-slate-200 bg-slate-50 px-4 py-3 text-sm">
            <div className="min-w-0">
              <p className="truncate font-medium text-slate-900">
                {selectedFile.name}
              </p>
              <p className="text-xs text-slate-500">
                {formatFileSize(selectedFile.size)}
              </p>
            </div>
            <button
              type="button"
              onClick={handleRemoveFile}
              disabled={isUploading}
              className="rounded border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
            >
              Remove
            </button>
          </div>
        )}

        {isUploading && (
          <div className="space-y-1.5 text-xs text-slate-600" aria-live="polite">
            <div className="flex justify-between font-medium">
              <span>Uploading invoice...</span>
              <span>{uploadProgress}%</span>
            </div>
            <div className="h-2 w-full overflow-hidden rounded-full bg-slate-200">
              <div
                className="h-full bg-blue-700"
                style={{ width: `${uploadProgress}%` }}
              />
            </div>
          </div>
        )}

        {errorMessage && (
          <p
            role="alert"
            className="rounded-md border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800"
          >
            {errorMessage}
          </p>
        )}

        {uploadedInvoice && (
          <div
            role="status"
            className="space-y-2 rounded-md border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900"
          >
            <p className="font-medium">
              Uploaded {uploadedInvoice.original_filename} ({uploadedInvoice.status})
            </p>
            <p className="font-mono text-xs">Invoice ID: {uploadedInvoice.id}</p>
            <div className="flex flex-wrap items-center gap-4 pt-1">
              <Link
                href={`/invoices/${uploadedInvoice.id}`}
                className="text-xs font-semibold text-emerald-900 underline underline-offset-4"
              >
                Open Invoice &amp; Extract Text
              </Link>
              <Link
                href="/invoices"
                className="text-xs font-medium underline underline-offset-4"
              >
                View Invoice History
              </Link>
            </div>
          </div>
        )}

        <div className="flex items-center justify-end gap-3 border-t border-slate-200 pt-4">
          <Link
            href="/"
            className="rounded-md border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            Back to Dashboard
          </Link>
          <button
            type="button"
            onClick={() => void handleUpload()}
            disabled={!selectedFile || isUploading}
            className="rounded-md bg-blue-700 px-4 py-2 text-sm font-medium text-white hover:bg-blue-800 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {isUploading ? "Uploading..." : "Upload"}
          </button>
        </div>
      </div>
    </div>
  );
}
