import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, apiJson, type Project } from "../api";
import { StatusBadge } from "../components/Status";

function initials(name: string) {
  return name.split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase() || "?";
}

export default function ProjectsPage() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [form, setForm] = useState({ name: "", client_name: "", industry: "", brief: "" });

  const load = () => api<Project[]>("/api/projects").then(setProjects).catch((e) => setError(e.message));
  useEffect(() => { load(); }, []);

  const create = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await apiJson("/api/projects", "POST", form);
      setForm({ name: "", client_name: "", industry: "", brief: "" });
      load();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const clients = new Set(projects.map((p) => p.client_name)).size;
  const inProgress = projects.filter((p) => !["won", "lost"].includes(p.status)).length;
  const approved = projects.filter((p) => ["approved", "sent", "won"].includes(p.status)).length;
  const stats = [
    { label: "Projects", value: projects.length },
    { label: "Clients", value: clients },
    { label: "In progress", value: inProgress },
    { label: "Approved or beyond", value: approved },
  ];

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-3xl font-semibold tracking-tight">Good to see you — <span className="grad-text">your pipeline at a glance</span></h1>
        {error && <p role="alert" className="mt-3 text-rose-300">{error}</p>}
      </header>

      <section className="grid grid-cols-2 gap-4 xl:grid-cols-4" aria-label="Pipeline summary">
        {stats.map((s) => (
          <div key={s.label} className="glass lift p-5">
            <p className="text-sm text-slate-400">{s.label}</p>
            <p className="grad-text mt-1 text-3xl font-bold">{s.value}</p>
          </div>
        ))}
      </section>

      <div className="grid gap-6 lg:grid-cols-3">
        <section className="lg:col-span-2" aria-label="Project list">
          {projects.length === 0 && (
            <div className="glass p-6 text-slate-300">No projects yet. Create one to start.</div>
          )}
          <ul className="grid gap-4 sm:grid-cols-2">
            {projects.map((p) => (
              <li key={p.id}>
                <Link to={`/projects/${p.id}`} className="glass lift flex h-full items-start gap-4 p-5">
                  <span aria-hidden className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl font-semibold text-white shadow-lg shadow-black/40"
                    style={{ background: "linear-gradient(135deg, rgb(var(--brand-600)), rgb(var(--accent)))" }}>
                    {initials(p.client_name || p.name)}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate font-medium">{p.name}</span>
                    <span className="mt-0.5 block text-sm text-slate-400">
                      {p.client_name} · {p.industry || "industry not set"}
                    </span>
                    <span className="mt-1 block text-xs text-slate-500">
                      Updated {new Date(p.updated_at).toLocaleDateString()}
                    </span>
                  </span>
                  <StatusBadge status={p.status} />
                </Link>
              </li>
            ))}
          </ul>
        </section>
        <form onSubmit={create} className="glass h-fit space-y-3 p-6" aria-labelledby="new-project">
          <h2 id="new-project" className="text-lg font-semibold">New project</h2>
          {(["name", "client_name", "industry"] as const).map((k) => (
            <label key={k} className="block text-sm capitalize">
              {k.replace("_", " ")}
              <input required={k !== "industry"} value={form[k]} onChange={(e) => setForm({ ...form, [k]: e.target.value })}
                className="mt-1 w-full rounded-lg border border-white/15 bg-slate-950/60 px-3 py-2" />
            </label>
          ))}
          <label className="block text-sm">
            Brief (paste or summarize)
            <textarea rows={4} value={form.brief} onChange={(e) => setForm({ ...form, brief: e.target.value })}
              className="mt-1 w-full rounded-lg border border-white/15 bg-slate-950/60 px-3 py-2" />
          </label>
          <button className="btn-primary w-full">Create project</button>
        </form>
      </div>
    </div>
  );
}
