import { useEffect, useState } from "react";
import { apiJson, api, downloadFile, type Artifact, type Project } from "../api";

interface Props {
  project: Project;
  proposal: Artifact | undefined;
  onChanged: () => Promise<void> | void;
  onMessage: (msg: string) => void;
}

const FORMATS = [
  { id: "pdf", label: "PDF" },
  { id: "docx", label: "Word (DOCX)" },
  { id: "html", label: "HTML" },
  { id: "md", label: "Markdown" },
] as const;

export default function PublishPanel({ project, proposal, onChanged, onMessage }: Props) {
  const [brand, setBrand] = useState({
    primary_color: project.brand?.primary_color ?? "#1f4e79",
    company_name: project.brand?.company_name ?? "",
    footer: project.brand?.footer ?? "",
  });
  const [reaudit, setReaudit] = useState<number>(project.reaudit_days ?? 0);
  const [figmaUrl, setFigmaUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const approved = proposal?.status === "approved";
  // Tokens are hashed at rest and shown once, at creation.
  const [createdUrl, setCreatedUrl] = useState("");
  const shareUrl = createdUrl;
  const hasActiveLink = Boolean(project.share_link_active) || Boolean(createdUrl);

  const run = async (label: string, fn: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await fn();
      onMessage(label);
      await onChanged();
    } catch (e) {
      onMessage((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="grid gap-6 lg:grid-cols-2" aria-label="Publish and share">
      <div className="space-y-4 glass p-6">
        <h2 className="text-lg font-semibold">Share with client</h2>
        {!approved && <p className="text-sm text-amber-200">Approve the proposal in the Proposal tab before sharing or exporting.</p>}
        {hasActiveLink ? (
          <div className="space-y-2">
            {shareUrl ? (
              <label className="block text-sm">Read-only link (shown once — copy it now)
                <input readOnly value={shareUrl} onFocus={(e) => e.target.select()}
                  className="mt-1 w-full rounded-lg border border-white/15 bg-slate-950 px-3 py-2 text-sm" />
              </label>
            ) : (
              <p className="text-sm">A portal link is live. It was shown once at creation and is stored only as a hash; create a new link below if it is lost.</p>
            )}
            <button disabled={busy} className="btn" onClick={() => run("Link revoked.", async () => { await apiJson(`/api/projects/${project.id}/share-link`, "DELETE"); setCreatedUrl(""); })}>
              Revoke link
            </button>
            <button disabled={!approved || busy} className="btn disabled:opacity-40"
              onClick={() => run("Share link created.", async () => {
                const r = await apiJson<{ path: string }>(`/api/projects/${project.id}/share-link`, "POST");
                setCreatedUrl(`${window.location.origin}${r.path}`);
              })}>
              Create new link for current version
            </button>
          </div>
        ) : (
          <button disabled={!approved || busy} className="btn disabled:opacity-40"
            onClick={() => run("Share link created.", async () => {
              const r = await apiJson<{ path: string }>(`/api/projects/${project.id}/share-link`, "POST");
              setCreatedUrl(`${window.location.origin}${r.path}`);
            })}>
            Create share link
          </button>
        )}
        <div className="pt-2">
          <h3 className="text-sm font-medium">Export proposal</h3>
          <div className="mt-2 flex flex-wrap gap-2">
            {FORMATS.map((f) => (
              <button key={f.id} disabled={!approved || busy} className="btn disabled:opacity-40"
                onClick={() => run(`${f.label} exported.`, () =>
                  downloadFile(`/api/projects/${project.id}/proposal/export?format=${f.id}`, "POST", `proposal.${f.id}`))}>
                {f.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      <form className="space-y-3 glass p-6" onSubmit={(e) => {
        e.preventDefault();
        run("Branding saved.", () => apiJson(`/api/projects/${project.id}/brand`, "PUT", brand));
      }}>
        <h2 className="text-lg font-semibold">Branding</h2>
        <label className="block text-sm">Company name
          <input value={brand.company_name} onChange={(e) => setBrand({ ...brand, company_name: e.target.value })}
            className="mt-1 w-full rounded-lg border border-white/15 bg-slate-950 px-3 py-2" />
        </label>
        <label className="block text-sm">Accent color
          <input type="color" value={brand.primary_color} onChange={(e) => setBrand({ ...brand, primary_color: e.target.value })}
            className="mt-1 h-10 w-24 rounded" />
        </label>
        <label className="block text-sm">Footer text (shown on PDF pages)
          <input value={brand.footer} onChange={(e) => setBrand({ ...brand, footer: e.target.value })}
            className="mt-1 w-full rounded-lg border border-white/15 bg-slate-950 px-3 py-2" />
        </label>
        <button disabled={busy} className="btn">Save branding</button>
        <p className="text-xs text-slate-400">Branding applies to proposals exported after you save and approve them.</p>
      </form>

      <form className="space-y-3 glass p-6" onSubmit={(e) => {
        e.preventDefault();
        run(reaudit ? `Re-audit every ${reaudit} days.` : "Re-audits turned off.", () =>
          apiJson(`/api/projects/${project.id}/reaudit`, "PUT", { days: reaudit }));
      }}>
        <h2 className="text-lg font-semibold">Scheduled re-audit</h2>
        <p className="text-sm text-slate-300">Re-checks the website and alerts you when scores drop.</p>
        <label className="block text-sm">Every (days, 0 = off)
          <input type="number" min={0} max={365} value={reaudit} onChange={(e) => setReaudit(Number(e.target.value))}
            className="mt-1 w-32 rounded-lg border border-white/15 bg-slate-950 px-3 py-2" />
        </label>
        <div className="flex gap-2">
          <button disabled={busy} className="btn">Save schedule</button>
          <button type="button" disabled={busy || !project.website_url} className="btn disabled:opacity-40"
            onClick={() => run("Re-audit finished. Check Alerts for changes.", () => apiJson("/api/scheduler/run-now", "POST"))}>
            Run now
          </button>
        </div>
      </form>

      <form className="space-y-3 glass p-6" onSubmit={(e) => {
        e.preventDefault();
        run("Figma file added to sources.", () => apiJson(`/api/projects/${project.id}/sources/figma`, "POST", { url: figmaUrl }))
          .then(() => setFigmaUrl(""));
      }}>
        <h2 className="text-lg font-semibold">Import Figma design</h2>
        <p className="text-sm text-slate-300">Needs your Figma token in Settings, and the file shared with that account.</p>
        <label className="block text-sm">Figma file link
          <input value={figmaUrl} onChange={(e) => setFigmaUrl(e.target.value)} placeholder="https://www.figma.com/design/…"
            className="mt-1 w-full rounded-lg border border-white/15 bg-slate-950 px-3 py-2" />
        </label>
        <button disabled={busy || !figmaUrl} className="btn">Import</button>
      </form>
      <FigmaHint />
    </section>
  );
}

function FigmaHint() {
  // Shows whether a token is configured, so the user knows why Figma import would fail.
  const [set, setSet] = useState<boolean | null>(null);
  useEffect(() => {
    api<{ figma_token_set: boolean }>("/api/settings").then((r) => setSet(r.figma_token_set)).catch(() => setSet(null));
  }, []);
  if (set === null || set) return null;
  return <p className="text-sm text-amber-200 lg:col-span-2">No Figma token yet. Add one in Settings to enable Figma import.</p>;
}
