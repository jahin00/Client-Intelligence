import { useEffect, useState } from "react";
import { api, apiJson } from "../api";
import ThemePicker, { BackgroundPicker } from "../components/ThemePicker";
import { BG_MODES, THEMES, currentBg, currentTheme } from "../theme";

interface Settings {
  figma_token_set: boolean;
  search_provider: "off" | "brave" | "tavily";
  search_key_set: boolean;
  proposal_template: string;
  default_template: string;
}

export default function SettingsPage() {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [figmaToken, setFigmaToken] = useState("");
  const [template, setTemplate] = useState("");
  const [searchKey, setSearchKey] = useState("");
  const [message, setMessage] = useState<string | null>(null);

  const load = () => api<Settings>("/api/settings").then((s) => {
    setSettings(s);
    setTemplate(s.proposal_template || s.default_template);
  }).catch((e) => setMessage((e as Error).message));
  useEffect(() => { load(); }, []);

  const save = async (body: object, ok: string) => {
    try {
      await apiJson("/api/settings", "PUT", body);
      setFigmaToken("");
      setMessage(ok);
      await load();
    } catch (e) {
      setMessage((e as Error).message);
    }
  };

  if (!settings) return <p className="text-slate-300">{message ?? "Loading settings…"}</p>;
  return (
    <div className="grid gap-8 lg:grid-cols-2">
      <section className="glass space-y-3 p-6" aria-labelledby="appearance">
        <h2 id="appearance" className="text-xl font-semibold">Appearance</h2>
        <p className="text-sm text-slate-300">
          Pick a colour theme. It applies everywhere immediately and is remembered on this computer.
          Current: <strong>{THEMES.find((t) => t.id === currentTheme())?.name ?? "Violet"}</strong>
        </p>
        <ThemePicker />
        <div className="flex flex-wrap gap-2 pt-1">
          {THEMES.map((t) => (
            <span key={t.id} className="rounded-full px-3 py-1 text-xs text-white shadow" style={{ background: t.swatch }}>
              {t.name}
            </span>
          ))}
        </div>
        <p className="pt-2 text-sm text-slate-300">
          Background: <strong>{BG_MODES.find((m) => m.id === currentBg())?.name ?? "Dark"}</strong> — Dark, Light,
          Off-white or White, independent of the colour theme.
        </p>
        <BackgroundPicker />
      </section>
      <form className="space-y-3 glass p-6" onSubmit={(e) => {
        e.preventDefault();
        save({ figma_token: figmaToken }, figmaToken ? "Figma token saved." : "Figma token cleared.");
      }}>
        <h1 className="text-xl font-semibold">Figma</h1>
        <p className="text-sm text-slate-300">
          {settings.figma_token_set ? "A token is saved on this computer." : "No token saved."} Create one at Figma → Settings → Security.
          It is stored only on this computer.
        </p>
        <label className="block text-sm">New personal access token
          <input type="password" autoComplete="off" value={figmaToken} onChange={(e) => setFigmaToken(e.target.value)}
            className="mt-1 w-full rounded-lg border border-white/15 bg-slate-950 px-3 py-2" />
        </label>
        <div className="flex gap-2">
          <button className="btn">Save token</button>
          {settings.figma_token_set && <button type="button" className="btn" onClick={() => save({ figma_token: "" }, "Figma token cleared.")}>Clear token</button>}
        </div>
      </form>

      <form className="space-y-3 glass p-6 lg:col-span-2" onSubmit={(e) => {
        e.preventDefault();
        save({ search_provider: settings.search_provider, ...(searchKey ? { search_api_key: searchKey } : {}) },
          "Web search settings saved.").then(() => setSearchKey(""));
      }}>
        <h2 className="text-xl font-semibold">Live web research (optional)</h2>
        <p className="text-sm text-slate-300">
          Off by default. When on, the app sends three search queries per run to the provider you choose, using your key
          and billing. Results are stored as unverified snippets with their source links. Check the provider's terms of use.
        </p>
        <label className="block text-sm">Provider
          <select value={settings.search_provider} onChange={(e) => setSettings({ ...settings, search_provider: e.target.value as Settings["search_provider"] })}
            className="mt-1 w-full rounded-lg border border-white/15 bg-slate-950 px-3 py-2">
            <option value="off">Off</option>
            <option value="brave">Brave Search</option>
            <option value="tavily">Tavily</option>
          </select>
        </label>
        <label className="block text-sm">API key {settings.search_key_set && <span className="text-emerald-300">(saved)</span>}
          <input type="password" autoComplete="off" value={searchKey} onChange={(e) => setSearchKey(e.target.value)}
            placeholder={settings.search_key_set ? "Leave blank to keep the saved key" : "Paste your key"}
            className="mt-1 w-full rounded-lg border border-white/15 bg-slate-950 px-3 py-2" />
        </label>
        <div className="flex gap-2">
          <button className="btn">Save web search</button>
          {settings.search_key_set && <button type="button" className="btn" onClick={() => save({ search_api_key: "" }, "Search key cleared.")}>Clear key</button>}
        </div>
      </form>

      <form className="space-y-3 glass p-6" onSubmit={(e) => {
        e.preventDefault();
        save({ proposal_template: template }, "Proposal layout saved.");
      }}>
        <h2 className="text-xl font-semibold">Proposal layout</h2>
        <p className="text-sm text-slate-300">
          Placeholders such as {"{{client_name}}"}, {"{{pricing}}"}, {"{{scope}}"} are filled in automatically.
          The layout must keep {"{{client_name}}"} and {"{{pricing}}"}.
        </p>
        <textarea rows={18} value={template} onChange={(e) => setTemplate(e.target.value)}
          className="w-full rounded-lg border border-white/15 bg-slate-950 p-3 font-mono text-xs" aria-label="Proposal template" />
        <div className="flex gap-2">
          <button className="btn">Save layout</button>
          <button type="button" className="btn" onClick={() => save({ proposal_template: "" }, "Layout reset to default.")}>Reset to default</button>
        </div>
      </form>
      {message && <p role="status" className="text-sm text-amber-200 lg:col-span-2">{message}</p>}
    </div>
  );
}
