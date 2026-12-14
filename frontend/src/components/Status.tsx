const STYLES: Record<string, string> = {
  draft: "bg-slate-500/20 text-slate-200",
  analyzing: "bg-sky-500/20 text-sky-200",
  needs_review: "bg-amber-500/20 text-amber-200",
  approved: "bg-emerald-500/20 text-emerald-200",
  sent: "bg-indigo-500/20 text-indigo-200",
  won: "bg-emerald-600/30 text-emerald-100",
  lost: "bg-rose-500/20 text-rose-200",
};

export function StatusBadge({ status }: { status: string }) {
  return (
    <span className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${STYLES[status] ?? STYLES.draft}`}>
      {status.replace("_", " ")}
    </span>
  );
}
