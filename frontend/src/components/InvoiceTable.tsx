import Link from "next/link";
import { StatusBadge } from "@/components/StatusBadge";
import type { InvoiceRecord } from "@/lib/api";
import { formatDateTime, formatFileSize } from "@/lib/format";

interface InvoiceTableProps {
  invoices: InvoiceRecord[];
  emptyMessage?: string;
}

function formatTotal(
  total: string | number | null | undefined,
  currency: string | null | undefined,
): string {
  if (total === null || total === undefined || total === "") {
    return "—";
  }
  return currency ? `${currency} ${total}` : String(total);
}

export function InvoiceTable({
  invoices,
  emptyMessage = "No invoices uploaded yet.",
}: InvoiceTableProps) {
  if (invoices.length === 0) {
    return (
      <div className="rounded-lg border border-dashed border-slate-300 bg-white px-4 py-10 text-center text-sm text-slate-600">
        <p>{emptyMessage}</p>
        <Link
          href="/upload"
          className="mt-3 inline-block rounded-md bg-blue-700 px-3.5 py-1.5 text-sm font-medium text-white hover:bg-blue-800"
        >
          Upload Invoice
        </Link>
      </div>
    );
  }

  return (
    <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
      <table className="w-full border-collapse text-left text-sm">
        <thead>
          <tr className="border-b border-slate-200 bg-slate-50/90 text-xs font-semibold uppercase tracking-wide text-slate-600">
            <th scope="col" className="px-4 py-3">
              Filename
            </th>
            <th scope="col" className="px-4 py-3">
              Vendor
            </th>
            <th scope="col" className="px-4 py-3">
              Invoice #
            </th>
            <th scope="col" className="px-4 py-3">
              Upload Date
            </th>
            <th scope="col" className="px-4 py-3 text-right">
              Total
            </th>
            <th scope="col" className="px-4 py-3">
              Verification
            </th>
            <th scope="col" className="px-4 py-3">
              Review Status
            </th>
            <th scope="col" className="px-4 py-3 text-right">
              Details
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-200">
          {invoices.map((invoice) => (
            <tr key={invoice.id} className="hover:bg-slate-50/60">
              <td className="px-4 py-3 font-medium text-slate-900">
                <Link
                  href={`/invoices/${invoice.id}`}
                  className="text-slate-900 hover:text-blue-700 hover:underline"
                >
                  {invoice.original_filename}
                </Link>
                <div className="text-xs font-normal text-slate-400">
                  {invoice.file_type} ({formatFileSize(invoice.file_size)})
                </div>
              </td>
              <td className="px-4 py-3 text-slate-700">
                {invoice.vendor_name ?? <span className="text-slate-400">—</span>}
              </td>
              <td className="whitespace-nowrap px-4 py-3 font-mono text-xs text-slate-700">
                {invoice.invoice_number ?? <span className="text-slate-400">—</span>}
              </td>
              <td className="whitespace-nowrap px-4 py-3 text-slate-600">
                {formatDateTime(invoice.uploaded_at)}
              </td>
              <td className="whitespace-nowrap px-4 py-3 text-right font-mono text-xs font-medium text-slate-900">
                {formatTotal(invoice.grand_total, invoice.currency)}
              </td>
              <td className="whitespace-nowrap px-4 py-3">
                <StatusBadge status={invoice.verification_status ?? "Unverified"} />
              </td>
              <td className="whitespace-nowrap px-4 py-3">
                <StatusBadge status={invoice.status} />
              </td>
              <td className="whitespace-nowrap px-4 py-3 text-right">
                <Link
                  href={`/invoices/${invoice.id}`}
                  className="text-xs font-medium text-blue-700 hover:text-blue-900 hover:underline"
                >
                  Open &rarr;
                </Link>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
