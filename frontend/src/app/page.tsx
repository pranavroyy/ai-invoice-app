"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { InvoiceTable } from "@/components/InvoiceTable";
import {
  fetchInvoices,
  NETWORK_ERROR_MESSAGE,
  type InvoiceRecord,
} from "@/lib/api";

interface DashboardState {
  invoices: InvoiceRecord[];
  error: string | null;
  retrying: boolean;
}

async function loadInvoices(
  signal?: AbortSignal,
): Promise<Omit<DashboardState, "retrying"> | null> {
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

export default function DashboardPage() {
  const [state, setState] = useState<DashboardState>({
    invoices: [],
    error: null,
    retrying: false,
  });

  useEffect(() => {
    const controller = new AbortController();
    void loadInvoices(controller.signal).then((result) => {
      if (result) setState({ ...result, retrying: false });
    });
    return () => controller.abort();
  }, []);

  const handleRetry = () => {
    setState((prev) => ({ ...prev, retrying: true }));
    void loadInvoices().then((result) => {
      if (result) setState({ ...result, retrying: false });
    });
  };

  const totalUploaded = state.invoices.length;
  const pendingReviews = state.invoices.filter(
    (invoice) => invoice.status === "Pending Review",
  ).length;
  const approvedInvoices = state.invoices.filter(
    (invoice) => invoice.status === "Approved",
  ).length;
  const recentUploads = state.invoices.slice(0, 5);

  return (
    <div className="space-y-8">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">Dashboard</h1>
          <p className="mt-1 text-sm text-slate-600">
            Overview of uploaded invoices and submission activity.
          </p>
        </div>

        <div className="flex items-center gap-3 text-sm">
          <Link
            href="/invoices"
            className="rounded-md border border-slate-300 bg-white px-3.5 py-2 font-medium text-slate-800 hover:bg-slate-50"
          >
            Invoice History
          </Link>
          <Link
            href="/upload"
            className="rounded-md bg-blue-700 px-3.5 py-2 font-medium text-white hover:bg-blue-800"
          >
            Upload Invoice
          </Link>
        </div>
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

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <div className="rounded-lg border border-slate-200 border-t-2 border-t-blue-600 bg-white p-5">
          <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Total Uploaded Invoices
          </p>
          <p className="mt-2 text-3xl font-semibold text-slate-900">
            {totalUploaded}
          </p>
        </div>
        <div className="rounded-lg border border-slate-200 border-t-2 border-t-amber-500 bg-white p-5">
          <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Pending Reviews
          </p>
          <p className="mt-2 text-3xl font-semibold text-slate-900">
            {pendingReviews}
          </p>
        </div>
        <div className="rounded-lg border border-slate-200 border-t-2 border-t-emerald-600 bg-white p-5">
          <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Approved Invoices
          </p>
          <p className="mt-2 text-3xl font-semibold text-slate-900">
            {approvedInvoices}
          </p>
        </div>
      </div>

      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-semibold text-slate-900">
            Recent Uploads
          </h2>
          <Link
            href="/invoices"
            className="text-sm font-medium text-blue-700 hover:text-blue-900"
          >
            View all &rarr;
          </Link>
        </div>

        <InvoiceTable
          invoices={recentUploads}
          emptyMessage="No recent uploads."
        />
      </section>
    </div>
  );
}
