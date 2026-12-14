import { useState } from "react";
import { apiJson, plainError, stageLabel } from "../api";

/**
 * Transition buttons rendered ONLY from the server's allowed_transitions,
 * so stage rules live in one place (backend lifecycle.py). A 409 from a
 * gate (e.g. send before approval) is shown in plain words.
 */
export default function LifecycleActions({
  projectId,
  allowed,
  onChanged,
  compact = false,
}: {
  projectId: string;
  allowed: string[];
  onChanged: () => void;
  compact?: boolean;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [lostOpen, setLostOpen] = useState(false);
  const [lostReason, setLostReason] = useState("");

  const move = async (toStage: string, note = "") => {
    setBusy(toStage);
    setError(null);
    try {
      await apiJson(`/api/projects/${projectId}/lifecycle/transition`, "POST", {
        to_stage: toStage,
        note,
      });
      setLostOpen(false);
      setLostReason("");
      onChanged();
    } catch (e) {
      setError(plainError(e));
    } finally {
      setBusy(null);
    }
  };

  if (allowed.length === 0) {
    return <p className="text-xs text-slate-400">Terminal stage — no further moves.</p>;
  }

  return (
    <div>
      <div className="flex flex-wrap gap-1.5" aria-label="Allowed next stages">
        {allowed.map((stage) =>
          stage === "lost" ? (
            <button
              key={stage}
              type="button"
              disabled={!!busy}
              onClick={() => setLostOpen(true)}
              className="rounded-lg bg-rose-500/15 px-2.5 py-1 text-xs font-medium text-rose-200 transition hover:bg-rose-500/25 disabled:opacity-40"
            >
              Mark lost…
            </button>
          ) : (
            <button
              key={stage}
              type="button"
              disabled={!!busy}
              onClick={() => move(stage)}
              className={`${compact ? "px-2.5 py-1 text-xs" : "px-3 py-1.5 text-sm"} rounded-lg bg-white/10 font-medium capitalize backdrop-blur transition hover:bg-white/20 disabled:opacity-40`}
            >
              {busy === stage ? "Moving…" : `→ ${stageLabel(stage)}`}
            </button>
          ),
        )}
      </div>
      {error && (
        <p role="alert" className="mt-2 text-xs text-rose-300">
          Blocked: {error}
        </p>
      )}
      {lostOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="lost-title"
        >
          <form
            className="glass w-full max-w-md space-y-3 p-6"
            onSubmit={(e) => {
              e.preventDefault();
              if (lostReason.trim()) move("lost", lostReason.trim());
            }}
          >
            <h2 id="lost-title" className="text-lg font-semibold">
              Mark deal lost
            </h2>
            <p className="text-sm text-slate-300">
              Lost is terminal — a revived deal starts as a new lead, so win-rate
              history is not rewritten. A reason is required.
            </p>
            <label className="block text-sm">
              Reason
              <textarea
                required
                rows={3}
                value={lostReason}
                onChange={(e) => setLostReason(e.target.value)}
                placeholder="e.g. Client chose a cheaper vendor (price)"
                className="mt-1 w-full rounded-lg border border-white/15 bg-slate-950/60 px-3 py-2"
              />
            </label>
            {error && (
              <p role="alert" className="text-sm text-rose-300">
                {error}
              </p>
            )}
            <div className="flex justify-end gap-2">
              <button type="button" className="btn" onClick={() => setLostOpen(false)}>
                Cancel
              </button>
              <button
                type="submit"
                disabled={!lostReason.trim() || !!busy}
                className="rounded-lg bg-rose-500/80 px-3 py-2 text-sm font-medium text-white transition hover:bg-rose-500 disabled:opacity-40"
              >
                Mark lost
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}

export function StageBadge({ stage }: { stage: string }) {
  const styles: Record<string, string> = {
    lead: "bg-slate-500/20 text-slate-200",
    qualified: "bg-sky-500/20 text-sky-200",
    discovery: "bg-sky-500/20 text-sky-200",
    proposal_draft: "bg-violet-500/20 text-violet-200",
    internal_review: "bg-amber-500/20 text-amber-200",
    sent: "bg-indigo-500/20 text-indigo-200",
    viewed: "bg-indigo-500/30 text-indigo-100",
    revision: "bg-orange-500/20 text-orange-200",
    accepted: "bg-emerald-500/25 text-emerald-100",
    handover: "bg-emerald-600/30 text-emerald-100",
    rejected: "bg-rose-500/15 text-rose-200",
    lost: "bg-rose-500/25 text-rose-100",
  };
  return (
    <span
      className={`rounded-full px-2.5 py-0.5 text-xs font-medium capitalize ${styles[stage] ?? styles.lead}`}
    >
      {stageLabel(stage)}
    </span>
  );
}

export function DemoBadge() {
  return (
    <span
      className="rounded-full bg-amber-400/20 px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-amber-200"
      title="Synthetic sample data — not a real client"
    >
      Synthetic demo
    </span>
  );
}
