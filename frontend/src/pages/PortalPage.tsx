import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api } from "../api";

interface PortalData {
  client_name: string;
  proposal_markdown: string;
  version: number;
  approved_at: string | null;
  brand: { primary_color?: string; company_name?: string; footer?: string };
}

/** Public, read-only client view. Reached through a share link; no sign-in. */
export default function PortalPage() {
  const { token = "" } = useParams();
  const [data, setData] = useState<PortalData | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<PortalData>(`/api/portal/${token}`).then(setData).catch((e) => setError((e as Error).message));
  }, [token]);

  if (error) return <p role="alert" className="text-rose-300">{error}</p>;
  if (!data) return <p className="text-slate-300">Loading proposal…</p>;
  const accent = data.brand?.primary_color ?? "#1f4e79";
  return (
    <article className="mx-auto max-w-3xl rounded-2xl bg-white p-8 text-slate-900">
      <p className="text-sm text-slate-500">
        {data.brand?.company_name && <span>{data.brand.company_name} · </span>}Version {data.version}
        {data.approved_at && ` · approved ${new Date(data.approved_at).toLocaleDateString()}`}
      </p>
      <h1 className="mt-2 text-xl font-semibold" style={{ color: accent }}>Proposal for {data.client_name}</h1>
      <pre className="mt-4 whitespace-pre-wrap font-sans leading-relaxed">{data.proposal_markdown}</pre>
      {data.brand?.footer && <p className="mt-8 border-t pt-3 text-xs text-slate-500">{data.brand.footer}</p>}
    </article>
  );
}
