interface StatusBadgeProps {
  status: string;
}

const STATUS_STYLES: Record<string, string> = {
  Uploaded: "border border-blue-200 bg-blue-50 text-blue-800",
  "Pending Review": "border border-amber-200 bg-amber-50 text-amber-800",
  Approved: "border border-emerald-200 bg-emerald-50 text-emerald-800",
  Rejected: "border border-rose-200 bg-rose-50 text-rose-800",
  Verified: "border border-emerald-200 bg-emerald-50 text-emerald-800",
  "Needs Review": "border border-amber-200 bg-amber-50 text-amber-800",
  "Potential Duplicate": "border border-rose-200 bg-rose-50 text-rose-800",
};

export function StatusBadge({ status }: StatusBadgeProps) {
  const style =
    STATUS_STYLES[status] ?? "border border-slate-200 bg-slate-100 text-slate-700";

  return (
    <span className={`inline-block rounded px-2 py-0.5 text-xs font-medium ${style}`}>
      {status}
    </span>
  );
}
