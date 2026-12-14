import { useCallback, useEffect, useMemo, useState } from "react";
import {
  api, apiJson, plainError, stageLabel,
  type Artifact, type Lifecycle, type Project, type ProposalVersion,
} from "../api";
import LifecycleActions, { DemoBadge, StageBadge } from "./LifecycleActions";
import { diffLines, diffSummary } from "../lib/diff";

const ATTESTATIONS = [
  "Scope, deliverables and exclusions reviewed",
  "Estimate, rate card and contingency reviewed",
  "Assumptions and open gaps reviewed — unverified claims are labelled",
  "Final document previewed as the client will see it",
];

function blockers(project: Project, lifecycle: Lifecycle | null, proposal?: Artifact): string[] {
  const out: string[] = [];
  const stage = lifecycle?.stage ?? project.lifecycle_stage ?? "lead";
  if (!proposal) out.push("Cannot send: no proposal drafted yet.");
  else if (proposal.status !== "approved")
    out.push(`Cannot send or export: proposal v${proposal.version} is not approved (status: ${proposal.status}). Approval binds to this exact version; any edit needs re-approval.`);
  if (stage === "internal_review" && proposal?.status === "approved")
    out.push("Approved and ready: use “→ sent” when a human has actually shared it. Nothing is auto-sent.");
  if (lifecycle?.valid_until && new Date(lifecycle.valid_until).getTime() < Date.now()
      && !["accepted", "handover", "lost"].includes(stage))
    out.push(`Proposal expired on ${new Date(lifecycle.valid_until).toLocaleDateString()} — it cannot be accepted. Re-issue a new version.`);
  if (stage === "lost")
    out.push(`Terminal: lost${lifecycle?.lost_reason ? ` — ${lifecycle.lost_reason}` : ""}. A revived deal starts as a new lead.`);
  if (stage === "revision")
    out.push("Client revision round: the revised version must be re-approved before it can be sent again.");
  return out;
}

export default function DealPanel({
  project, artifacts, onChanged, onMessage,
}: {
  project: Project;
  artifacts: Artifact[];
  onChanged: () => Promise<void> | void;
  onMessage: (m: string) => void;
}) {
  const [lifecycle, setLifecycle] = useState<Lifecycle | null>(null);
  const [versions, setVersions] = useState<ProposalVersion[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [checks, setChecks] = useState<boolean[]>(ATTESTATIONS.map(() => false));
  const [ackUnverified, setAckUnverified] = useState(false);
  const [validUntil, setValidUntil] = useState("");
  const [approving, setApproving] = useState(false);
  const [diffAgainst, setDiffAgainst] = useState<"previous" | "original">("previous");
  const [scopeiqText, setScopeiqText] = useState("");
  const [importing, setImporting] = useState(false);

  const proposal = artifacts.filter((a) => a.kind === "proposal")[0];
  const estimate = artifacts.filter((a) => a.kind === "estimate")[0]?.payload;

  const load = useCallback(async () => {
    const [lc, vs] = await Promise.all([
      api<Lifecycle>(`/api/projects/${project.id}/lifecycle`),
      api<ProposalVersion[]>(`/api/projects/${project.id}/proposal/versions`),
    ]);
    setLifecycle(lc);
    setVersions(vs);
  }, [project.id]);

  useEffect(() => { load().catch((e) => setError(plainError(e))); }, [load, artifacts]);

  const refresh = async () => { await load(); await onChanged(); };

  const approve = async () => {
    if (!proposal) return;
    setApproving(true);
    setError(null);
    try {
      await apiJson(`/api/artifacts/${proposal.id}/approve`, "POST", {
        note: `Attested: ${ATTESTATIONS.filter((_, i) => checks[i]).join("; ")}`,
        acknowledge_unverified: ackUnverified,
        valid_until: validUntil ? new Date(validUntil).toISOString() : null,
      });
      onMessage(`Proposal v${proposal.version} approved (bound to its content hash).`);
      setChecks(ATTESTATIONS.map(() => false));
      await refresh();
    } catch (e) {
      setError(plainError(e));
    } finally {
      setApproving(false);
    }
  };

  const importScopeiq = async () => {
    setImporting(true);
    setError(null);
    try {
      const parsed = JSON.parse(scopeiqText);
      const body = parsed && typeof parsed === "object" && "project_model" in parsed
        ? parsed
        : { project_model: parsed };
      const out = await apiJson<any>(`/api/projects/${project.id}/scopeiq/import`, "POST", body);
      onMessage(
        `ScopeIQ model imported (effort_source=scopeiq, no CIP contingency added). ` +
        `Proposal v${out.proposal_version ?? out.version ?? ""} drafted; approval gate applies.`,
      );
      setScopeiqText("");
      await refresh();
    } catch (e) {
      setError(e instanceof SyntaxError ? "That is not valid JSON." : plainError(e));
    } finally {
      setImporting(false);
    }
  };

  const latest = versions[versions.length - 1];
  const baseline = diffAgainst === "original" ? versions[0] : versions[versions.length - 2];
  const diff = useMemo(
    () => (latest && baseline && latest.id !== baseline.id
      ? diffLines(baseline.markdown, latest.markdown)
      : []),
    [latest, baseline],
  );
  const summary = diffSummary(diff);
  const allChecked = checks.every(Boolean);

  return (
    <div className="space-y-6">
      {error && <p role="alert" className="text-sm text-rose-300">{error}</p>}

      <section className="grid gap-6 lg:grid-cols-2">
        <div className="glass space-y-4 p-6">
          <h2 className="flex flex-wrap items-center gap-2 text-lg font-semibold">
            Deal stage {lifecycle && <StageBadge stage={lifecycle.stage} />}
            {project.is_demo && <DemoBadge />}
          </h2>
          {lifecycle?.valid_until && (
            <p className="text-sm text-slate-300">
              Proposal valid until {new Date(lifecycle.valid_until).toLocaleDateString()}
            </p>
          )}
          {lifecycle && (
            <LifecycleActions
              projectId={project.id}
              allowed={lifecycle.allowed_transitions}
              onChanged={refresh}
            />
          )}
          <div aria-label="Blockers">
            <h3 className="text-sm font-medium">Blockers</h3>
            <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-amber-100">
              {blockers(project, lifecycle, proposal).map((b) => <li key={b}>{b}</li>)}
              {blockers(project, lifecycle, proposal).length === 0 && (
                <li className="text-slate-300">None — the next allowed move is available above.</li>
              )}
            </ul>
          </div>
        </div>

        <div className="glass p-6">
          <h2 className="text-lg font-semibold">Timeline</h2>
          <ol className="mt-3 space-y-2 text-sm" aria-label="Lifecycle events">
            {(lifecycle?.events ?? []).map((e, i) => (
              <li key={i} className="flex flex-wrap gap-x-2 border-b border-white/5 pb-2">
                <span className="text-slate-400">{new Date(e.at).toLocaleString()}</span>
                <span className="capitalize">
                  {e.from_stage ? `${stageLabel(e.from_stage)} → ` : ""}{stageLabel(e.to_stage)}
                </span>
                <span className="text-slate-400">by {e.actor}</span>
                {e.note && <span className="w-full text-slate-300">{e.note}</span>}
              </li>
            ))}
            {(lifecycle?.events.length ?? 0) === 0 && (
              <li className="text-slate-400">No lifecycle events recorded yet.</li>
            )}
          </ol>
          {lifecycle && lifecycle.view_count > 0 && (
            <p className="mt-3 text-xs text-slate-400">
              Portal opened {lifecycle.view_count} time(s)
              {lifecycle.first_viewed_at
                ? `, first ${new Date(lifecycle.first_viewed_at).toLocaleString()}`
                : ""} — an open is not evidence the proposal was read.
            </p>
          )}
        </div>
      </section>

      <section className="glass space-y-4 p-6" aria-label="Approval">
        <h2 className="text-lg font-semibold">Approval attestation</h2>
        {!proposal && <p className="text-sm text-slate-300">No proposal drafted yet.</p>}
        {proposal && proposal.status === "approved" && (
          <p className="text-sm text-emerald-200">
            Proposal v{proposal.version} approved by {proposal.approved_by ?? "reviewer"}.
            Editing it creates a new unapproved version.
          </p>
        )}
        {proposal && proposal.status !== "approved" && (
          <>
            <p className="text-sm text-slate-300">
              Approving proposal v{proposal.version} binds approval to its content hash.
              Export, share links and sending stay blocked (409) until then. Local
              single-user mode: author and approver may be the same person — this is a
              process gate, not separation of duties.
            </p>
            <ul className="space-y-2 text-sm">
              {ATTESTATIONS.map((label, i) => (
                <li key={label}>
                  <label className="flex items-start gap-2">
                    <input
                      type="checkbox"
                      checked={checks[i]}
                      onChange={(e) => setChecks(checks.map((c, j) => (j === i ? e.target.checked : c)))}
                      className="mt-1"
                    />
                    {label}
                  </label>
                </li>
              ))}
              <li>
                <label className="flex items-start gap-2">
                  <input type="checkbox" checked={ackUnverified}
                    onChange={(e) => setAckUnverified(e.target.checked)} className="mt-1" />
                  I acknowledge any unverified claims outside the Assumptions section
                  (only needed if the gate reports them)
                </label>
              </li>
            </ul>
            <label className="block max-w-xs text-sm">
              Proposal valid until (optional)
              <input type="date" value={validUntil} onChange={(e) => setValidUntil(e.target.value)}
                className="mt-1 w-full rounded-lg border border-white/15 bg-slate-950/60 px-3 py-2" />
            </label>
            <button onClick={approve} disabled={!allChecked || approving} className="btn-primary disabled:opacity-40">
              {approving ? "Approving…" : `Approve proposal v${proposal.version}`}
            </button>
            {!allChecked && (
              <p className="text-xs text-slate-400">Complete every attestation to approve.</p>
            )}
          </>
        )}
      </section>

      <section className="glass space-y-4 p-6" aria-label="Proposal versions">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-lg font-semibold">Proposal versions</h2>
          {versions.length > 1 && (
            <div className="flex gap-1" role="group" aria-label="Diff baseline">
              {(["previous", "original"] as const).map((mode) => (
                <button key={mode} type="button" onClick={() => setDiffAgainst(mode)}
                  aria-pressed={diffAgainst === mode}
                  className={`rounded-full px-3 py-1 text-xs ${diffAgainst === mode ? "bg-white/15 font-medium" : "bg-white/5 hover:bg-white/10"}`}>
                  Diff vs {mode === "previous" ? "previous" : "AI original (v1)"}
                </button>
              ))}
            </div>
          )}
        </div>
        <ul className="space-y-1 text-sm">
          {versions.map((v) => (
            <li key={v.id} className="flex flex-wrap gap-x-3 border-b border-white/5 py-1.5">
              <span className="font-medium">v{v.version}</span>
              <span className="capitalize text-slate-300">{v.status}</span>
              <span className="text-slate-400">by {v.created_by}</span>
              <span className="text-slate-400">{new Date(v.created_at).toLocaleString()}</span>
              {v.generator?.provider && (
                <span className="text-slate-400">
                  generator: {v.generator.provider}
                  {v.generator.provider === "mock" ? " (deterministic offline mock, not an LLM)" : ""}
                </span>
              )}
              {v.approved_by && <span className="text-emerald-200">approved by {v.approved_by}</span>}
            </li>
          ))}
          {versions.length === 0 && <li className="text-slate-400">No proposal versions yet.</li>}
        </ul>
        {latest && baseline && latest.id !== baseline.id && (
          <div>
            <p className="text-sm text-slate-300">
              v{baseline.version} → v{latest.version}:{" "}
              <span className="text-emerald-300">+{summary.added} line(s)</span>,{" "}
              <span className="text-rose-300">−{summary.removed} line(s)</span>
            </p>
            <pre className="mt-2 max-h-80 overflow-auto rounded bg-slate-950 p-4 text-xs leading-relaxed" aria-label="Version diff">
              {diff.filter((l) => l.kind !== "same").map((l, i) => (
                <div key={i} className={l.kind === "added" ? "text-emerald-300" : "text-rose-300"}>
                  {l.kind === "added" ? "+ " : "− "}{l.text || " "}
                </div>
              ))}
              {summary.added + summary.removed === 0 && <div>No text differences.</div>}
            </pre>
          </div>
        )}
      </section>

      <section className="grid gap-6 lg:grid-cols-2">
        <div className="glass space-y-3 p-6" aria-label="Estimate basis">
          <h2 className="text-lg font-semibold">Estimate basis</h2>
          {!estimate && <p className="text-sm text-slate-300">No estimate yet.</p>}
          {estimate && (
            <>
              <p className="text-sm">
                Effort source:{" "}
                <strong>{estimate.effort_source === "scopeiq"
                  ? "ScopeIQ import (no CIP contingency — uncertainty already in P50/P80)"
                  : "CIP size bands (standalone, indicative)"}</strong>
              </p>
              <p className="grad-text text-2xl font-bold">
                {estimate.currency} {Number(estimate.cost_low).toLocaleString()} –{" "}
                {Number(estimate.cost_high).toLocaleString()}
                {estimate.cost_working != null && (
                  <span className="text-base font-medium text-slate-300">
                    {" "}(working {Number(estimate.cost_working).toLocaleString()})
                  </span>
                )}
              </p>
              {estimate.range_only && (
                <p role="alert" className="rounded-lg border border-amber-400/30 bg-amber-400/10 px-3 py-2 text-sm text-amber-100">
                  Range only — discovery phase first. Unresolved gaps exceed the
                  contingency cap, so a point quote would hide unquotable scope.
                </p>
              )}
              {Array.isArray(estimate.line_items) && (
                <table className="w-full text-left text-sm">
                  <caption className="sr-only">Estimate line items</caption>
                  <tbody>
                    {estimate.line_items.map((li: any) => (
                      <tr key={li.label} className="border-t border-white/10">
                        <td className="py-1.5">{li.label}</td>
                        <td className="py-1.5 text-right">{Number(li.amount).toLocaleString()}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              {estimate.contingency && (
                <p className="text-xs text-slate-400">
                  Contingency {estimate.contingency.pct}% (uncapped {estimate.contingency.uncapped_pct}%,
                  cap {estimate.contingency.cap_pct}%) on {estimate.contingency.gap_count} distinct
                  gap(s). {estimate.contingency.basis}
                </p>
              )}
              <details className="text-xs text-slate-400">
                <summary className="cursor-pointer text-sm text-slate-300">
                  Formula inputs (snapshot frozen into this version)
                </summary>
                <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap rounded bg-slate-950 p-3">
                  {JSON.stringify(estimate.input_snapshot ?? estimate, null, 2)}
                </pre>
              </details>
            </>
          )}
        </div>

        <div className="glass space-y-3 p-6" aria-label="ScopeIQ import">
          <h2 className="text-lg font-semibold">Import ScopeIQ ProjectModel</h2>
          <p className="text-sm text-slate-300">
            Paste a <code>.scopeiq.json</code> export (or the wrapper with
            <code> project_model</code>). Imported effort is used exactly — CIP adds
            rate/discount/validity only, never a second contingency. Unknown schema
            versions and duplicate traceability ids are rejected (422).
          </p>
          <label className="block text-sm">
            ProjectModel JSON
            <textarea
              rows={6}
              value={scopeiqText}
              onChange={(e) => setScopeiqText(e.target.value)}
              placeholder='{"schema_version": 1, ...}'
              className="mt-1 w-full rounded-lg border border-white/15 bg-slate-950/60 px-3 py-2 font-mono text-xs"
            />
          </label>
          <label className="block text-sm">
            …or choose the file
            <input
              type="file"
              accept=".json,application/json"
              className="mt-1 block w-full text-sm"
              onChange={async (e) => {
                const f = e.target.files?.[0];
                if (f) setScopeiqText(await f.text());
              }}
            />
          </label>
          <button onClick={importScopeiq} disabled={!scopeiqText.trim() || importing}
            className="btn disabled:opacity-40">
            {importing ? "Importing…" : "Import ScopeIQ model"}
          </button>
        </div>
      </section>
    </div>
  );
}
