import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, apiJson, plainError, stageLabel, type Project } from "../api";
import LifecycleActions, { DemoBadge, StageBadge } from "../components/LifecycleActions";

const STAGE_ORDER = [
  "lead", "qualified", "discovery", "proposal_draft", "internal_review",
  "sent", "viewed", "revision", "accepted", "handover", "rejected", "lost",
];

function validUntilNote(p: Project): string | null {
  if (!p.valid_until) return null;
  const date = new Date(p.valid_until);
  const expired = date.getTime() < Date.now();
  return `Proposal valid until ${date.toLocaleDateString()}${expired ? " (expired — cannot be accepted)" : ""}`;
}

export default function DealsPage() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [resetting, setResetting] = useState(false);

  const load = useCallback(
    () => api<Project[]>("/api/projects").then(setProjects).catch((e) => setError(plainError(e))),
    [],
  );
  useEffect(() => { load(); }, [load]);

  const resetDemo = async () => {
    if (!window.confirm("Delete the synthetic demo deals and reseed them? Real projects are not touched."))
      return;
    setResetting(true);
    setMessage(null);
    try {
      const out = await apiJson<{ deleted: number; seeded: number }>("/api/demo/reset", "POST");
      setMessage(`Demo reset: ${out.deleted} synthetic deal(s) removed, ${out.seeded} reseeded.`);
      await load();
    } catch (e) {
      setError(plainError(e));
    } finally {
      setResetting(false);
    }
  };

  const demoCount = projects.filter((p) => p.is_demo).length;
  const byStage = STAGE_ORDER.map((stage) => ({
    stage,
    deals: projects.filter((p) => (p.lifecycle_stage ?? "lead") === stage),
  })).filter((col) => col.deals.length > 0);

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-3xl font-semibold tracking-tight">
            Deal board — <span className="grad-text">client lifecycle</span>
          </h1>
          <p className="mt-1 text-sm text-slate-400">
            Buttons show only the moves the server allows from each stage. Sending is
            gated on an approved proposal; try it on the internal-review demo deal.
          </p>
        </div>
        <button onClick={resetDemo} disabled={resetting} className="btn disabled:opacity-40">
          {resetting ? "Resetting demo…" : "Reset synthetic demo"}
        </button>
      </header>

      {demoCount > 0 && (
        <p role="note" className="rounded-xl border border-amber-400/30 bg-amber-400/10 px-4 py-3 text-sm text-amber-100">
          Synthetic demo data: {demoCount} seeded sample deal(s) are on this board
          (badged “Synthetic demo”). They are not real clients — do not quote their
          numbers as results.
        </p>
      )}
      {error && <p role="alert" className="text-rose-300">{error}</p>}
      {message && <p role="status" className="text-sm text-emerald-200">{message}</p>}
      {projects.length === 0 && !error && (
        <div className="glass p-6 text-slate-300">No deals yet. Create a project first.</div>
      )}

      <div className="flex gap-4 overflow-x-auto pb-4" aria-label="Deals by lifecycle stage">
        {byStage.map(({ stage, deals }) => (
          <section key={stage} className="w-72 shrink-0" aria-label={`${stageLabel(stage)} deals`}>
            <h2 className="mb-3 flex items-center gap-2 text-sm font-semibold capitalize">
              <StageBadge stage={stage} />
              <span className="text-slate-400">{deals.length}</span>
            </h2>
            <ul className="space-y-3">
              {deals.map((p) => (
                <li key={p.id} className="glass space-y-2 p-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <Link to={`/projects/${p.id}`} className="font-medium hover:underline">
                      {p.name}
                    </Link>
                    {p.is_demo && <DemoBadge />}
                  </div>
                  <p className="text-sm text-slate-400">
                    {p.client_name} · {p.industry || "industry not set"}
                  </p>
                  {validUntilNote(p) && (
                    <p className="text-xs text-slate-400">{validUntilNote(p)}</p>
                  )}
                  {p.lifecycle_stage === "lost" && p.lost_reason && (
                    <p className="text-xs text-rose-200">Lost: {p.lost_reason}</p>
                  )}
                  {p.sent_proposal_version != null && (
                    <p className="text-xs text-slate-400">
                      Sent proposal v{p.sent_proposal_version}
                      {p.revision_count ? ` · ${p.revision_count} revision round(s)` : ""}
                    </p>
                  )}
                  <LifecycleActions
                    projectId={p.id}
                    allowed={p.allowed_transitions ?? []}
                    onChanged={load}
                    compact
                  />
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
    </div>
  );
}
