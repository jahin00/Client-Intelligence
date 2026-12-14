import { lazy, Suspense, useCallback, useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api, apiJson, desktopApi, type Artifact, type DesktopResult, type Project, type SceneData, type Source } from "../api";
import { StatusBadge } from "../components/Status";
import PublishPanel from "../components/PublishPanel";
import DealPanel from "../components/DealPanel";
import { DemoBadge, StageBadge } from "../components/LifecycleActions";
const Scene3D = lazy(() => import("../components/Scene3D"));
const EstimateChart3D = lazy(() => import("../components/EstimateChart3D"));

type Tab = "overview" | "deal" | "findings" | "solutions" | "estimate" | "proposal" | "client" | "publish" | "audit";
const TABS: Tab[] = ["overview", "deal", "findings", "solutions", "estimate", "proposal", "client", "publish", "audit"];
const TAB_LABELS: Record<Tab, string> = {
  overview: "Overview", deal: "Deal", findings: "Findings", solutions: "Solutions", estimate: "Estimate",
  proposal: "Proposal", client: "Client side", publish: "Publish", audit: "Audit",
};

interface AuditRow { actor: string; action: string; at: string }

export default function ProjectPage() {
  const { id = "" } = useParams();
  const [project, setProject] = useState<Project | null>(null);
  const [artifacts, setArtifacts] = useState<Artifact[]>([]);
  const [scene, setScene] = useState<SceneData | null>(null);
  const [audit, setAudit] = useState<AuditRow[]>([]);
  const [tab, setTab] = useState<Tab>("overview");
  const [show3D, setShow3D] = useState(true);
  const [chart3D, setChart3D] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [url, setUrl] = useState("");
  const [sources, setSources] = useState<Source[]>([]);
  const [uploadResults, setUploadResults] = useState<DesktopResult[]>([]);
  const [inDesktop, setInDesktop] = useState(false);

  const load = useCallback(async () => {
    const [p, arts, sc, log, srcs] = await Promise.all([
      api<Project>(`/api/projects/${id}`),
      api<Artifact[]>(`/api/projects/${id}/artifacts`),
      api<SceneData>(`/api/projects/${id}/scene`),
      api<AuditRow[]>(`/api/projects/${id}/audit`),
      api<Source[]>(`/api/projects/${id}/sources`),
    ]);
    setProject(p); setArtifacts(arts); setScene(sc); setAudit(log); setSources(srcs);
  }, [id]);

  useEffect(() => { load().catch((e) => setMessage(e.message)); }, [load]);
  useEffect(() => { desktopApi().then((b) => setInDesktop(!!b)); }, []);

  const runJob = async (kind: "analyze" | "design" | "propose" | "web_research") => {
    setBusy(kind); setMessage(null);
    try {
      const { job_id } = await apiJson(`/api/projects/${id}/jobs/${kind}`, "POST");
      for (let i = 0; i < 120; i++) {
        const job = await api<{ status: string; error: string | null }>(`/api/jobs/${job_id}`);
        if (job.status === "succeeded") break;
        if (job.status === "failed") throw new Error(job.error ?? "Job failed");
        await new Promise((r) => setTimeout(r, 1000));
      }
      await load();
      setMessage(`${kind} finished.`);
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  /** Desktop window: native file picker, files are uploaded and reported one by one. */
  const pickInDesktop = async () => {
    const bridge = await desktopApi();
    if (!bridge) return false;
    setBusy("upload"); setMessage(null); setUploadResults([]);
    try {
      const out = await bridge.pick_and_upload(id);
      if (out.cancelled) { setMessage("No files chosen."); return true; }
      setUploadResults(out.results);
      const failed = out.results.filter((r: DesktopResult) => !r.ok).length;
      setMessage(failed ? `${out.results.length - failed} added, ${failed} not added. See the list below.` : `${out.results.length} file(s) added.`);
      await load();
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setBusy(null);
    }
    return true;
  };

  /** Browser fallback: the normal file input. */
  const upload = async (file: File) => {
    if (await pickInDesktop()) return;
    const form = new FormData();
    form.append("file", file);
    setBusy("upload"); setUploadResults([]);
    try {
      const res = await fetch(`/api/projects/${id}/sources/files`, { method: "POST", body: form });
      const body = await res.json();
      if (!res.ok) throw new Error(body.detail);
      setMessage(`Added ${body.name}.`);
      await load();
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const addUrl = async () => {
    setBusy("url");
    try {
      await apiJson(`/api/projects/${id}/sources/url`, "POST", { url });
      setUrl(""); setMessage("URL added."); await load();
    } catch (e) {
      setMessage((e as Error).message);
    } finally { setBusy(null); }
  };

  const deleteSource = async (source: Source) => {
    if (!window.confirm(`Delete "${source.name}" from this project? Analysis results already generated stay, but the file itself will be removed.`)) return;
    setBusy("delete");
    try {
      await api(`/api/projects/${id}/sources/${source.id}`, { method: "DELETE" });
      setMessage(`Deleted ${source.name}.`);
      await load();
    } catch (e) {
      setMessage((e as Error).message);
    } finally { setBusy(null); }
  };

  const approve = async (artifactId: string) => {
    await apiJson(`/api/artifacts/${artifactId}/approve`, "POST", { note: "" });
    setMessage("Approved."); await load();
  };

  const exportAs = async (format: "md" | "html" | "docx" | "pdf") => {
    const bridge = await desktopApi();
    if (bridge) {
      const out = await bridge.pick_and_save_export(id, format);
      if (out.ok) setMessage(`Saved to ${out.path}`);
      else if (!out.cancelled) setMessage(out.detail);
      return;
    }
    const res = await fetch(`/api/projects/${id}/proposal/export?format=${format}`, { method: "POST" });
    if (!res.ok) { setMessage((await res.json()).detail); return; }
    const blob = await res.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `proposal.${format}`;
    a.click();
    URL.revokeObjectURL(a.href);
  };

  const byKind = (kind: string) => artifacts.filter((a) => a.kind === kind);
  const estimate = byKind("estimate")[0]?.payload;
  const proposal = byKind("proposal")[0];
  const gaps = byKind("gap");
  const features = byKind("feature");
  const shareUrl = project?.share_link_active ? "active" : ""; // token itself is shown once at creation, never stored
  const proposalApproved = proposal?.status === "approved";
  const businessNext = !sources.length
    ? "Add a brief or website to start."
    : !byKind("finding").length && !byKind("problem").length
      ? "Run Analyze to extract findings."
      : !estimate
        ? "Run Design & estimate."
        : !proposal
          ? "Run Draft proposal."
          : !proposalApproved
            ? "Review and approve the proposal."
            : shareUrl
              ? "Shared with the client. Nothing waiting on you."
              : "Approved. Create the share link in Publish to send it to the client.";
  const clientNext = !proposal
    ? "Nothing yet. The client sees the proposal once it is drafted, approved, and shared."
    : !proposalApproved
      ? "Nothing yet. The proposal is still internal until a reviewer approves it."
      : !shareUrl
        ? "Proposal is approved but not shared yet. Create the share link in Publish."
        : gaps.length
          ? `Proposal is live for the client. ${gaps.length} open question(s) are waiting on the client.`
          : "Proposal is live for the client. No open questions.";

  if (!project) return <p className="text-slate-300">{message ?? "Loading project…"}</p>;

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">{project.name}</h1>
          <p className="text-sm text-slate-400">{project.client_name} · {project.industry || "industry not set"}</p>
        </div>
        <div className="flex items-center gap-3">
          {project.is_demo && <DemoBadge />}
          {project.lifecycle_stage && <StageBadge stage={project.lifecycle_stage} />}
          <StatusBadge status={project.status} />
          <span className="text-xs text-slate-400">AI budget {project.tokens_used}/{project.token_budget} tokens</span>
        </div>
      </header>

      <div className="flex flex-wrap gap-2" role="tablist" aria-label="Project sections">
        {TABS.map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} onClick={() => setTab(t)}
            style={tab === t ? { background: "linear-gradient(135deg, rgb(var(--brand-600)), rgb(var(--accent)))" } : undefined}
            className={`rounded-full px-4 py-1.5 text-sm backdrop-blur transition ${tab === t ? "text-white shadow-lg shadow-black/40" : "bg-white/5 hover:bg-white/10"}`}>
            {TAB_LABELS[t]}
          </button>
        ))}
      </div>

      <div className="flex flex-wrap gap-2" aria-label="Pipeline actions">
        <button disabled={!!busy} onClick={() => runJob("analyze")} className="btn">1. Analyze</button>
        <button disabled={!!busy} onClick={() => runJob("design")} className="btn">2. Design & estimate</button>
        <button disabled={!!busy} onClick={() => runJob("propose")} className="btn">3. Draft proposal</button>
        <button disabled={!!busy} onClick={() => runJob("web_research")} className="btn" title="Requires a search provider in Settings">
          Web research (optional)
        </button>
        {busy && <span role="status" className="self-center text-sm text-slate-300">Working: {busy}…</span>}
      </div>
      {message && <p role="status" className="text-sm text-amber-200">{message}</p>}

      {tab === "overview" && (
        <>
        <section className="grid gap-6 lg:grid-cols-2" aria-label="Business and client operations">
          <div className="glass p-6">
            <h2 className="text-lg font-semibold">Business side <span className="text-sm font-normal text-slate-400">(your operations)</span></h2>
            <dl className="mt-3 grid grid-cols-2 gap-3 text-sm">
              <div><dt className="text-slate-400">Sources</dt><dd className="text-base font-medium">{sources.length}</dd></div>
              <div><dt className="text-slate-400">Findings</dt><dd className="text-base font-medium">{byKind("finding").length + byKind("problem").length}</dd></div>
              <div><dt className="text-slate-400">Features scoped</dt><dd className="text-base font-medium">{features.length}</dd></div>
              <div><dt className="text-slate-400">Estimate</dt><dd className="text-base font-medium">{estimate ? `${estimate.currency} ${Number(estimate.cost_low).toLocaleString()} – ${Number(estimate.cost_high).toLocaleString()}` : "not run"}</dd></div>
              <div><dt className="text-slate-400">Proposal</dt><dd className="text-base font-medium">{proposal ? `v${proposal.version} · ${proposal.status}` : "not drafted"}</dd></div>
              <div><dt className="text-slate-400">Open gaps (internal)</dt><dd className="text-base font-medium">{gaps.length}</dd></div>
            </dl>
            <p className="mt-4 text-sm text-slate-300"><span className="text-slate-400">Next step:</span> {businessNext}</p>
          </div>
          <div className="glass p-6">
            <h2 className="text-lg font-semibold">Client side <span className="text-sm font-normal text-slate-400">(what {project.client_name} sees)</span></h2>
            <dl className="mt-3 grid grid-cols-2 gap-3 text-sm">
              <div><dt className="text-slate-400">Proposal visible</dt><dd className="text-base font-medium">{shareUrl ? "Yes — live link" : "No"}</dd></div>
              <div><dt className="text-slate-400">Open questions for client</dt><dd className="text-base font-medium">{gaps.length}</dd></div>
              <div><dt className="text-slate-400">Client website</dt><dd className="truncate text-base font-medium">{project.website_url ?? "not set"}</dd></div>
              <div><dt className="text-slate-400">Industry</dt><dd className="text-base font-medium">{project.industry || "not set"}</dd></div>
            </dl>
            <p className="mt-4 text-sm text-slate-300"><span className="text-slate-400">Client status:</span> {clientNext}</p>
            <div className="mt-4 flex flex-wrap gap-2">
              <button onClick={() => setTab("client")} className="btn">Open client side</button>
              {/* Portal token is shown once at creation (hashed at rest), so no preview link here. */}
            </div>
          </div>
        </section>
        <section className="grid gap-6 lg:grid-cols-2">
          <div className="space-y-4 glass p-6">
            <h2 className="text-lg font-semibold">Add sources</h2>
            {inDesktop ? (
              <div>
                <p className="text-sm">Upload brief, deck, spreadsheet, or saved site (HTML)</p>
                <button disabled={!!busy} onClick={() => pickInDesktop()} className="btn mt-2">
                  {busy === "upload" ? "Adding files…" : "Choose files…"}
                </button>
              </div>
            ) : (
              <label className="block text-sm">
                Upload brief, deck, spreadsheet, or saved site (HTML)
                <input type="file" className="mt-2 block w-full text-sm"
                  accept=".pdf,.docx,.pptx,.xlsx,.csv,.txt,.md,.html,.htm,.png,.jpg,.jpeg"
                  onChange={(e) => e.target.files?.[0] && upload(e.target.files[0])} />
              </label>
            )}
            {uploadResults.length > 0 && (
              <ul className="space-y-1 text-sm" aria-label="Upload results">
                {uploadResults.map((r) => (
                  <li key={r.name} className={r.ok ? "text-emerald-300" : "text-rose-300"}>
                    {r.ok ? "Added" : "Not added"} {r.name}: {r.detail}
                  </li>
                ))}
              </ul>
            )}
            <div>
              <h3 className="text-sm font-medium">Sources in this project ({sources.length})</h3>
              <ul className="mt-2 divide-y divide-white/10 rounded-lg border border-white/10 text-sm" aria-label="Sources">
                {sources.length === 0 && <li className="p-3 text-slate-400">No sources yet.</li>}
                {sources.map((s) => (
                  <li key={s.id} className="flex items-center justify-between gap-3 p-3">
                    <span className="truncate">{s.name}</span>
                    <span className="shrink-0 text-slate-400">
                      {s.kind}{s.meta?.pages ? ` · ${s.meta.pages} pages` : ""}{s.meta?.word_count ? ` · ${s.meta.word_count} words` : ""}
                      {s.meta?.needs_ocr ? " · needs OCR" : ""}
                    </span>
                    <button type="button" disabled={!!busy} onClick={() => deleteSource(s)}
                      aria-label={`Delete ${s.name}`}
                      className="shrink-0 rounded-lg px-2 py-1 text-xs font-medium text-rose-300 transition hover:bg-rose-500/15">
                      Delete
                    </button>
                  </li>
                ))}
              </ul>
            </div>
            <div className="flex gap-2">
              <input aria-label="Public website URL" value={url} onChange={(e) => setUrl(e.target.value)}
                placeholder="https://example.com" className="flex-1 rounded-lg border border-white/15 bg-slate-950 px-3 py-2 text-sm" />
              <button disabled={!url || !!busy} onClick={addUrl} className="btn">Fetch</button>
            </div>
            <p className="text-xs text-slate-400">Fetches respect robots.txt and block private network addresses.</p>
          </div>
          <div className="glass p-6">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-lg font-semibold">Overview in 3D</h2>
              <button onClick={() => setShow3D(!show3D)} aria-pressed={show3D} className="text-sm text-brand-500 underline">
                {show3D ? "Hide 3D (show list)" : "Show 3D"}
              </button>
            </div>
            {show3D && scene && scene.nodes.length > 0 && (
              <Suspense fallback={<p className="text-sm text-slate-400">Loading 3D view…</p>}>
                <Scene3D data={scene} />
              </Suspense>
            )}
            <ul className="mt-4 space-y-2 text-sm" aria-label="Accessible overview list">
              {(scene?.nodes ?? []).map((n) => (
                <li key={n.id} className="flex justify-between rounded bg-white/5 px-3 py-2">
                  <span>{n.label}</span>
                  <span className="text-slate-300">{n.type === "problem" ? `severity ${n.severity}` : n.priority}</span>
                </li>
              ))}
              {(!scene || scene.nodes.length === 0) && <li className="text-slate-400">Run analysis to see findings.</li>}
            </ul>
          </div>
          <div className="glass p-6 lg:col-span-2">
            <h2 className="text-lg font-semibold">Open gaps before work starts</h2>
            <ul className="mt-3 list-disc space-y-1 pl-5 text-sm">
              {byKind("gap").map((g) => <li key={g.id}>{g.payload.title}: {g.payload.detail}</li>)}
              {byKind("gap").length === 0 && <li>No gaps detected, or analysis has not run yet.</li>}
            </ul>
          </div>
        </section>
        </>
      )}

      {tab === "deal" && (
        <DealPanel project={project} artifacts={artifacts} onChanged={load} onMessage={setMessage} />
      )}

      {tab === "findings" && (
        <section className="space-y-4">
          <h2 className="text-lg font-semibold">Problems</h2>
          {byKind("problem").map((a) => (
            <article key={a.id} className="glass-sm p-4">
              <h3 className="font-medium">{a.payload.title}</h3>
              <p className="text-sm text-slate-300">{a.payload.detail}</p>
              <p className="mt-2 text-xs text-slate-400">Confidence {Math.round(a.confidence * 100)}% · {a.source_ids.length} source(s)</p>
            </article>
          ))}
          <h2 className="pt-4 text-lg font-semibold">Web research <span className="text-sm font-normal text-amber-200">(unverified snippets)</span></h2>
          {byKind("research").filter((a) => a.key === "web").map((a) => (
            <div key={a.id} className="space-y-2">
              <p className="text-xs text-slate-400">{a.payload.warning}</p>
              {(a.payload.results as { title: string; url: string; snippet: string; query: string }[]).map((r) => (
                <article key={r.url} className="glass-sm p-4 text-sm">
                  <a href={r.url} target="_blank" rel="noreferrer noopener" className="font-medium text-brand-500 underline">{r.title}</a>
                  <p className="mt-1 text-slate-300">{r.snippet}</p>
                  <p className="mt-1 text-xs text-slate-500">Query: {r.query}</p>
                </article>
              ))}
              {a.payload.results.length === 0 && <p className="text-sm text-slate-400">No results for these queries.</p>}
            </div>
          ))}
          {byKind("research").filter((a) => a.key === "web").length === 0 && (
            <p className="text-sm text-slate-400">Not run. Turn on a search provider in Settings, then click "Web research".</p>
          )}
          <h2 className="pt-4 text-lg font-semibold">Requirements from the brief</h2>
          {byKind("finding").map((a) => (
            <article key={a.id} className="glass-sm p-4 text-sm">
              <p>{a.payload.evidence}</p>
              <p className="mt-1 text-xs text-slate-400">{a.payload.page ? `Source ${a.payload.page}` : "Source: brief"}</p>
            </article>
          ))}
        </section>
      )}

      {tab === "solutions" && (
        <section className="space-y-4">
          {byKind("solution").flatMap((a) => a.payload.solutions as { solution: string; addresses: string[] }[]).map((s) => (
            <article key={s.solution} className="glass-sm p-4">
              <h3 className="font-medium">{s.solution}</h3>
              <p className="text-sm text-slate-400">Addresses: {s.addresses.join("; ") || "general improvement"}</p>
            </article>
          ))}
          <h2 className="pt-4 text-lg font-semibold">Features</h2>
          <table className="w-full text-left text-sm">
            <caption className="sr-only">Features with priority and size</caption>
            <thead><tr className="text-slate-300"><th scope="col" className="p-2">Feature</th><th scope="col">Priority</th><th scope="col">Size</th><th scope="col">Acceptance</th></tr></thead>
            <tbody>
              {byKind("feature").map((f) => (
                <tr key={f.id} className="border-t border-white/10">
                  <td className="p-2">{f.payload.name}</td><td>{f.payload.priority}</td><td>{f.payload.band}</td>
                  <td>{(f.payload.acceptance as string[]).join("; ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {tab === "estimate" && (
        <section className="glass p-6">
          {estimate ? (
            <>
              <h2 className="text-lg font-semibold">Estimate</h2>
              <p className="grad-text mt-2 text-3xl font-bold">{estimate.currency} {estimate.cost_low.toLocaleString()} – {estimate.cost_high.toLocaleString()}</p>
              <p className="text-sm text-slate-300">{estimate.total_hours} hours · about {estimate.timeline_weeks} weeks · {estimate.contingency_pct}% contingency</p>
              {estimate.hours_by_role && (
                <div className="mt-6 space-y-2">
                  <div className="flex items-center justify-between">
                    <h3 className="text-sm font-medium">Hours by role</h3>
                    <div className="flex gap-1" role="group" aria-label="Chart style">
                      <button type="button" onClick={() => setChart3D(false)} aria-pressed={!chart3D}
                        className={`rounded-full px-3 py-1 text-xs ${!chart3D ? "bg-white/15 font-medium" : "bg-white/5 hover:bg-white/10"}`}>2D bars</button>
                      <button type="button" onClick={() => setChart3D(true)} aria-pressed={chart3D}
                        className={`rounded-full px-3 py-1 text-xs ${chart3D ? "bg-white/15 font-medium" : "bg-white/5 hover:bg-white/10"}`}>3D plot</button>
                    </div>
                  </div>
                  {chart3D ? (
                    <Suspense fallback={<p className="text-sm text-slate-400">Loading 3D plot…</p>}>
                      <EstimateChart3D data={estimate.hours_by_role as Record<string, number>} />
                    </Suspense>
                  ) : Object.entries(estimate.hours_by_role as Record<string, number>).map(([role, hours]) => {
                    const max = Math.max(...Object.values(estimate.hours_by_role as Record<string, number>));
                    return (
                      <div key={role} className="flex items-center gap-3 text-sm">
                        <span className="w-20 capitalize text-slate-300">{role}</span>
                        <div className="h-3 flex-1 overflow-hidden rounded-full bg-white/5">
                          <div className="h-full rounded-full" style={{ width: `${max ? (hours / max) * 100 : 0}%`, background: "linear-gradient(90deg, rgb(var(--brand-600)), rgb(var(--accent)))" }} />
                        </div>
                        <span className="w-14 text-right">{hours}h</span>
                      </div>
                    );
                  })}
                </div>
              )}
              <ul className="mt-4 list-disc pl-5 text-sm">{(estimate.assumptions as string[]).map((a) => <li key={a}>{a}</li>)}</ul>
            </>
          ) : <p>Run "Design & estimate" first.</p>}
        </section>
      )}

      {tab === "proposal" && (
        <section className="space-y-4 glass p-6">
          {proposal ? (
            <>
              <p className="text-sm">Proposal v{proposal.version} · status <strong>{proposal.status}</strong>
                {proposal.approved_by && ` · approved by ${proposal.approved_by}`}</p>
              <pre className="max-h-96 overflow-auto whitespace-pre-wrap rounded bg-slate-950 p-4 text-xs">{proposal.payload.markdown}</pre>
              <div className="flex flex-wrap gap-2">
                {proposal.status !== "approved" && <button onClick={() => approve(proposal.id)} className="btn">Approve proposal</button>}
                {(["pdf", "docx", "html", "md"] as const).map((f) => (
                  <button key={f} onClick={() => exportAs(f)} disabled={proposal.status !== "approved"} className="btn disabled:opacity-40">
                    Export {f.toUpperCase()}
                  </button>
                ))}
              </div>
              {proposal.status !== "approved" && <p className="text-xs text-slate-400">Export unlocks after a reviewer approves the proposal.</p>}
            </>
          ) : <p>Run "Draft proposal" after design.</p>}
        </section>
      )}

      {tab === "client" && (
        <section className="grid gap-6 lg:grid-cols-2" aria-label="Client side operations">
          <div className="space-y-4 glass p-6">
            <h2 className="text-lg font-semibold">Client: {project.client_name}</h2>
            <dl className="space-y-2 text-sm">
              <div className="flex justify-between gap-3"><dt className="text-slate-400">Industry</dt><dd>{project.industry || "not set"}</dd></div>
              <div className="flex justify-between gap-3"><dt className="text-slate-400">Website</dt><dd className="truncate">{project.website_url ?? "not set"}</dd></div>
              <div className="flex justify-between gap-3"><dt className="text-slate-400">Project status</dt><dd>{project.status}</dd></div>
              <div className="flex justify-between gap-3"><dt className="text-slate-400">Proposal</dt><dd>{proposal ? `v${proposal.version} · ${proposal.status}` : "not drafted"}</dd></div>
              <div className="flex justify-between gap-3"><dt className="text-slate-400">Shared with client</dt><dd>{shareUrl ? "Yes — read-only portal link is live" : "No"}</dd></div>
            </dl>
            {shareUrl ? (
              <div className="space-y-2">
                <p className="text-sm">A read-only portal link is live for the approved version it was created for. The link itself was shown once at creation and is stored only as a hash; create a new one in Publish if it is lost, or revoke it there.</p>
              </div>
            ) : (
              <p className="text-sm text-amber-200">{clientNext}</p>
            )}
          </div>

          <div className="space-y-4 glass p-6">
            <h2 className="text-lg font-semibold">What the client is being asked</h2>
            <p className="text-sm text-slate-300">These open questions come from the gap analysis. Work cannot be fully scoped until the client answers them.</p>
            <ul className="list-disc space-y-2 pl-5 text-sm">
              {gaps.map((g) => (
                <li key={g.id}><span className="font-medium">{g.payload.title}:</span> {g.payload.detail}</li>
              ))}
              {gaps.length === 0 && <li className="text-slate-400">No open questions. Either analysis has not run, or the brief covered everything.</li>}
            </ul>
          </div>

          <div className="space-y-4 glass p-6 lg:col-span-2">
            <h2 className="text-lg font-semibold">What the client sees in the proposal</h2>
            {estimate ? (
              <>
                <p className="grad-text text-3xl font-bold">{estimate.currency} {Number(estimate.cost_low).toLocaleString()} – {Number(estimate.cost_high).toLocaleString()}
                </p>
                <p className="text-sm text-slate-300">{estimate.total_hours} hours · about {estimate.timeline_weeks} weeks · {estimate.contingency_pct}% contingency included</p>
                <h3 className="pt-2 text-sm font-medium">Scope the client is approving</h3>
                <ul className="list-disc space-y-1 pl-5 text-sm">
                  {features.map((f) => (
                    <li key={f.id}>{f.payload.name} <span className="text-slate-400">({f.payload.priority})</span></li>
                  ))}
                  {features.length === 0 && <li className="text-slate-400">No features yet. Run Design & estimate.</li>}
                </ul>
                <div className="grid gap-4 pt-2 md:grid-cols-2">
                  <div>
                    <h3 className="text-sm font-medium">Assumptions (client responsibilities)</h3>
                    <ul className="mt-1 list-disc space-y-1 pl-5 text-sm text-slate-300">
                      {(estimate.assumptions as string[]).map((a) => <li key={a}>{a}</li>)}
                    </ul>
                  </div>
                  <div>
                    <h3 className="text-sm font-medium">Exclusions</h3>
                    <ul className="mt-1 list-disc space-y-1 pl-5 text-sm text-slate-300">
                      {(estimate.exclusions as string[]).map((a) => <li key={a}>{a}</li>)}
                    </ul>
                  </div>
                </div>
              </>
            ) : (
              <p className="text-sm text-slate-400">No estimate yet. Run "Design & estimate" on the Overview tab — the client view fills in from the same numbers.</p>
            )}
          </div>
        </section>
      )}

      {tab === "publish" && (
        <PublishPanel project={project} proposal={proposal} onChanged={load} onMessage={setMessage} />
      )}

      {tab === "audit" && (
        <section className="glass p-6">
          <h2 className="text-lg font-semibold">Audit trail</h2>
          <table className="mt-3 w-full text-left text-sm">
            <thead><tr className="text-slate-300"><th scope="col" className="p-2">When</th><th scope="col">Actor</th><th scope="col">Action</th></tr></thead>
            <tbody>
              {audit.map((r, i) => (
                <tr key={i} className="border-t border-white/10"><td className="p-2">{new Date(r.at).toLocaleString()}</td><td>{r.actor}</td><td>{r.action}</td></tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
    </div>
  );
}
