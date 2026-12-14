import { useEffect, useState } from "react";
import { api, apiJson } from "../api";

interface Alert { id: string; title: string; body: string; read: boolean; created_at: string }

export default function AlertsPage({ onChange }: { onChange: () => void }) {
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const load = () => api<Alert[]>("/api/notifications").then(setAlerts);
  useEffect(() => { load(); }, []);

  const markRead = async (id: string) => {
    await apiJson(`/api/notifications/${id}/read`, "POST");
    await load();
    onChange();
  };

  return (
    <section>
      <h1 className="text-2xl font-semibold">Alerts</h1>
      <ul className="mt-4 divide-y divide-white/10 glass">
        {alerts.length === 0 && <li className="p-6 text-slate-300">No alerts. Scheduled re-audits will appear here.</li>}
        {alerts.map((a) => (
          <li key={a.id} className={`flex items-start justify-between gap-4 p-4 ${a.read ? "opacity-60" : ""}`}>
            <div>
              <p className="font-medium">{a.title}</p>
              <p className="text-sm text-slate-300">{a.body}</p>
              <p className="text-xs text-slate-500">{new Date(a.created_at).toLocaleString()}</p>
            </div>
            {!a.read && <button className="btn shrink-0" onClick={() => markRead(a.id)}>Mark read</button>}
          </li>
        ))}
      </ul>
    </section>
  );
}
