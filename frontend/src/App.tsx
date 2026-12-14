import { NavLink, Route, Routes } from "react-router-dom";
import { useEffect, useState } from "react";
import { api } from "./api";
import { applyBg, applyTheme, currentBg, currentTheme } from "./theme";
import ThemePicker, { BackgroundPicker } from "./components/ThemePicker";
import ProjectsPage from "./pages/ProjectsPage";
import ProjectPage from "./pages/ProjectPage";
import DealsPage from "./pages/DealsPage";
import AnalyticsPage from "./pages/AnalyticsPage";
import PortalPage from "./pages/PortalPage";
import SettingsPage from "./pages/SettingsPage";
import AlertsPage from "./pages/AlertsPage";

const NAV = [
  { to: "/", label: "Projects", end: true },
  { to: "/deals", label: "Deal board", end: false },
  { to: "/analytics", label: "Analytics", end: false },
  { to: "/alerts", label: "Alerts", end: false },
  { to: "/settings", label: "Settings", end: false },
];

export default function App() {
  const [unread, setUnread] = useState(0);
  const [demoDeals, setDemoDeals] = useState(0);
  const refreshUnread = () =>
    api<{ read: boolean }[]>("/api/notifications").then((rows) => setUnread(rows.filter((r) => !r.read).length)).catch(() => setUnread(0));
  useEffect(() => {
    refreshUnread();
    api<{ is_demo?: boolean }[]>("/api/projects")
      .then((rows) => setDemoDeals(rows.filter((r) => r.is_demo).length))
      .catch(() => setDemoDeals(0));
  }, []);
  useEffect(() => { applyTheme(currentTheme()); applyBg(currentBg()); }, []);

  const navLink = ({ isActive }: { isActive: boolean }) =>
    `flex items-center justify-between rounded-xl px-4 py-2.5 text-sm font-medium transition ${
      isActive ? "text-white shadow-lg shadow-black/40" : "text-slate-300 hover:bg-white/5 hover:text-white"
    }`;
  const navStyle = ({ isActive }: { isActive: boolean }) =>
    isActive ? { background: "linear-gradient(135deg, rgb(var(--brand-600)), rgb(var(--accent)))" } : undefined;

  return (
    <div className="min-h-screen text-slate-100">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:bg-white focus:p-2 focus:text-black">
        Skip to content
      </a>
      <div className="mx-auto flex min-h-screen w-full max-w-[90rem] flex-col lg:flex-row">
        <aside className="glass m-3 mb-0 flex flex-row items-center gap-3 p-4 lg:sticky lg:top-3 lg:m-3 lg:mb-3 lg:h-[calc(100vh-1.5rem)] lg:w-64 lg:shrink-0 lg:flex-col lg:items-stretch">
          <div className="flex items-center gap-3 px-1">
            <span aria-hidden className="flex h-10 w-10 items-center justify-center rounded-xl text-lg font-bold text-white shadow-lg shadow-black/40"
              style={{ background: "linear-gradient(135deg, rgb(var(--brand-600)), rgb(var(--accent)))" }}>
              CI
            </span>
            <div className="leading-tight">
              <p className="font-semibold tracking-tight">Client Intelligence</p>
              <p className="text-xs text-slate-400">Proposal platform</p>
            </div>
          </div>
          <nav className="flex flex-1 flex-row gap-1 lg:mt-8 lg:flex-col" aria-label="Main">
            {NAV.map((item) => (
              <NavLink key={item.to} to={item.to} end={item.end} className={navLink} style={navStyle}>
                <span>{item.label}</span>
                {item.to === "/alerts" && unread > 0 && (
                  <span className="rounded-full bg-rose-500 px-2 text-xs text-white">{unread}</span>
                )}
              </NavLink>
            ))}
          </nav>
          <div className="hidden px-1 lg:block">
            <p className="mb-2 text-xs uppercase tracking-wide text-slate-400">Colour theme</p>
            <ThemePicker />
            <p className="mb-2 mt-4 text-xs uppercase tracking-wide text-slate-400">Background</p>
            <BackgroundPicker />
          </div>
        </aside>
        <div className="min-w-0 flex-1">
          <div className="flex items-center justify-end px-4 pt-3 lg:hidden">
            <ThemePicker compact />
          </div>
          <main id="main" className="px-4 py-6 lg:px-8">
            {demoDeals > 0 && (
              <p role="note" className="mb-4 rounded-xl border border-amber-400/30 bg-amber-400/10 px-4 py-2.5 text-sm text-amber-100">
                Synthetic demo data is present ({demoDeals} seeded sample deal(s), badged
                “Synthetic demo”). Not real clients — reset it from the Deal board.
              </p>
            )}
            <Routes>
              <Route path="/" element={<ProjectsPage />} />
              <Route path="/deals" element={<DealsPage />} />
              <Route path="/analytics" element={<AnalyticsPage />} />
              <Route path="/projects/:id" element={<ProjectPage />} />
              <Route path="/alerts" element={<AlertsPage onChange={refreshUnread} />} />
              <Route path="/settings" element={<SettingsPage />} />
              <Route path="/portal/:token" element={<PortalPage />} />
              <Route path="*" element={<p>Page not found.</p>} />
            </Routes>
          </main>
        </div>
      </div>
    </div>
  );
}
