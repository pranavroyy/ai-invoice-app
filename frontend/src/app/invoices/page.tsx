"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { InvoiceTable } from "@/components/InvoiceTable";
import {
  fetchInvoices,
  NETWORK_ERROR_MESSAGE,
  type InvoiceHistoryFilters,
  type InvoiceRecord,
} from "@/lib/api";

interface HistoryState {
  invoices: InvoiceRecord[];
  error: string | null;
  loading: boolean;
}

async function loadInvoiceHistory(
  filters: InvoiceHistoryFilters,
  signal?: AbortSignal,
): Promise<Omit<HistoryState, "loading"> | null> {
  try {
    const invoices = await fetchInvoices(signal, filters);
    return { invoices, error: null };
  } catch (error) {
    if (signal?.aborted) return null;
    return {
      invoices: [],
      error:
        error instanceof Error ? error.message : NETWORK_ERROR_MESSAGE,
    };
  }
}

export default function InvoiceHistoryPage() {
  const [vendorInput, setVendorInput] = useState("");
  const [invoiceNumberInput, setInvoiceNumberInput] = useState("");
  const [verificationStatusInput, setVerificationStatusInput] = useState("");
  const [appliedFilters, setAppliedFilters] = useState<InvoiceHistoryFilters>(
    {},
  );

  const [state, setState] = useState<HistoryState>({
    invoices: [],
    error: null,
    loading: true,
  });

  useEffect(() => {
    const controller = new AbortController();
    void loadInvoiceHistory(appliedFilters, controller.signal).then(
      (result) => {
        if (result) setState({ ...result, loading: false });
      },
    );
    return () => controller.abort();
  }, [appliedFilters]);

  const handleApplyFilters = (event: React.FormEvent) => {
    event.preventDefault();
    setState((prev) => ({ ...prev, loading: true, error: null }));
    setAppliedFilters({
      vendor: vendorInput.trim(),
      invoiceNumber: invoiceNumberInput.trim(),
      verificationStatus: verificationStatusInput,
    });
  };

  const handleClearFilters = () => {
    setVendorInput("");
    setInvoiceNumberInput("");
    setVerificationStatusInput("");
    setState((prev) => ({ ...prev, loading: true, error: null }));
    setAppliedFilters({});
  };

  const handleRetry = () => {
    setState((prev) => ({ ...prev, loading: true, error: null }));
    void loadInvoiceHistory(appliedFilters).then((result) => {
      if (result) setState({ ...result, loading: false });
    });
  };

  const hasActiveFilters = Boolean(
    appliedFilters.vendor ||
      appliedFilters.invoiceNumber ||
      appliedFilters.verificationStatus,
  );

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">
            Invoice History
          </h1>
          <p className="mt-1 text-sm text-slate-600">
            Search and filter persisted invoice records by vendor, invoice
            number, and verification status.
          </p>
        </div>

        <Link
          href="/upload"
          className="rounded-md bg-blue-700 px-3.5 py-2 text-sm font-medium text-white hover:bg-blue-800"
        >
          Upload Invoice
        </Link>
      </div>

      {/* Search and Filter Bar */}
      <form
        onSubmit={handleApplyFilters}
        className="grid grid-cols-1 gap-3 rounded-lg border border-slate-200 bg-white p-4 sm:grid-cols-4"
      >
        <div className="space-y-1">
          <label
            htmlFor="filter-vendor"
            className="block text-xs font-medium uppercase tracking-wide text-slate-600"
          >
            Vendor
          </label>
          <input
            id="filter-vendor"
            type="text"
            value={vendorInput}
            onChange={(e) => setVendorInput(e.target.value)}
            placeholder="Search by vendor..."
            className="w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm text-slate-900 focus:border-blue-600 focus:outline-none"
          />
        </div>

        <div className="space-y-1">
          <label
            htmlFor="filter-invoice-number"
            className="block text-xs font-medium uppercase tracking-wide text-slate-600"
          >
            Invoice Number
          </label>
          <input
            id="filter-invoice-number"
            type="text"
            value={invoiceNumberInput}
            onChange={(e) => setInvoiceNumberInput(e.target.value)}
            placeholder="Search by invoice #..."
            className="w-full rounded-md border border-slate-300 px-3 py-1.5 font-mono text-sm text-slate-900 focus:border-blue-600 focus:outline-none"
          />
        </div>

        <div className="space-y-1">
          <label
            htmlFor="filter-verification"
            className="block text-xs font-medium uppercase tracking-wide text-slate-600"
          >
            Verification Status
          </label>
          <select
            id="filter-verification"
            value={verificationStatusInput}
            onChange={(e) => {
              const nextStatus = e.target.value;
              setVerificationStatusInput(nextStatus);
              setState((prev) => ({ ...prev, loading: true, error: null }));
              setAppliedFilters({
                vendor: vendorInput.trim(),
                invoiceNumber: invoiceNumberInput.trim(),
                verificationStatus: nextStatus,
              });
            }}
            className="w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900 focus:border-blue-600 focus:outline-none"
          >
            <option value="">All statuses</option>
            <option value="Verified">Verified</option>
            <option value="Needs Review">Needs Review</option>
            <option value="Potential Duplicate">Potential Duplicate</option>
            <option value="Unverified">Unverified</option>
          </select>
        </div>

        <div className="flex items-end gap-2">
          <button
            type="submit"
            disabled={state.loading}
            className="rounded-md bg-slate-900 px-4 py-1.5 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            {state.loading ? "Searching..." : "Search"}
          </button>
          {hasActiveFilters && (
            <button
              type="button"
              onClick={handleClearFilters}
              className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              Clear
            </button>
          )}
        </div>
      </form>

      {state.error && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
        >
          <span>{state.error}</span>
          <button
            type="button"
            onClick={handleRetry}
            disabled={state.loading}
            className="rounded border border-rose-300 bg-white px-2.5 py-1 text-xs font-medium text-rose-800 hover:bg-rose-100 disabled:opacity-50"
          >
            {state.loading ? "Retrying..." : "Retry"}
          </button>
        </div>
      )}

      <InvoiceTable
        invoices={state.invoices}
        emptyMessage={
          hasActiveFilters
            ? "No invoices match the current search or filter criteria."
            : "No invoices uploaded yet."
        }
      />
    </div>
  );
}
