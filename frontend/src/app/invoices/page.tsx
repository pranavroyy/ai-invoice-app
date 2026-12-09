"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { InvoiceTable } from "@/components/InvoiceTable";
import {
  fetchInvoices,
  NETWORK_ERROR_MESSAGE,
  type InvoiceRecord,
} from "@/lib/api";

interface HistoryState {
  invoices: InvoiceRecord[];
  error: string | null;
  retrying: boolean;
}

async function loadInvoiceHistory(
  signal?: AbortSignal,
): Promise<Omit<HistoryState, "retrying"> | null> {
  try {
    const invoices = await fetchInvoices(signal);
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
  const [state, setState] = useState<HistoryState>({
    invoices: [],
    error: null,
    retrying: false,
  });

  useEffect(() => {
    const controller = new AbortController();
    void loadInvoiceHistory(controller.signal).then((result) => {
      if (result) setState({ ...result, retrying: false });
    });
    return () => controller.abort();
  }, []);

  const handleRetry = () => {
    setState((prev) => ({ ...prev, retrying: true }));
    void loadInvoiceHistory().then((result) => {
      if (result) setState({ ...result, retrying: false });
    });
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">
            Invoice History
          </h1>
          <p className="mt-1 text-sm text-slate-600">
            All uploaded invoice documents and their current status.
          </p>
        </div>

        <Link
          href="/upload"
          className="rounded-md bg-blue-700 px-3.5 py-2 text-sm font-medium text-white hover:bg-blue-800"
        >
          Upload Invoice
        </Link>
      </div>

      {state.error && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
        >
          <span>{state.error}</span>
          <button
            type="button"
            onClick={handleRetry}
            disabled={state.retrying}
            className="rounded border border-rose-300 bg-white px-2.5 py-1 text-xs font-medium text-rose-800 hover:bg-rose-100 disabled:opacity-50"
          >
            {state.retrying ? "Retrying..." : "Retry"}
          </button>
        </div>
      )}

      <InvoiceTable invoices={state.invoices} />
    </div>
  );
}
